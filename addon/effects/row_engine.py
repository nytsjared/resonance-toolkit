"""Fill an `NG_ES_Master` copy from its master's row in `data/master_map.json`: the row's rules, forced and
reset inputs, folds of game switches the group does not have, opacity and fade routing, the particle rules, and
what is reported for a permutation that is not supported."""


from ..shading import routing, values
from ..core import json_read, naming, paths
from ..core import reroute


GROUP = "NG_ES_Master"
UV_SWITCHES = {"Noise_UVSwitch": "UVSwitch", "Base_UVSwitch": "Base_UVSwitch G",
               "Second_UVSwitch": "Second_UVSwitch G", "Mask_UVSwitch": "Mask_UVSwitch G",
               "Dissolve_UVSwitch": "Dissolve_UVSwitch G"}
UV_INDEX = {0: 0.0, 2: 1.0}             # TEXCOORD0 -> the group's UV0, TEXCOORD2 -> its UV1
# The Alpha Test panel. The offset is the literal the game's pixel shader uses, assumed for every Masked copy.
USE_ALPHA_TEST, CLIP, CLIP_OFFSET = "UseAlphaTest", "OpacityMaskClipValue", "AlphaTestOffset"
ALPHA_TEST_OFFSET = 0.333
BLEND_MASKED = "BLEND_Masked"
# The map rows' rule fields, read the same way as the prototype effect placer reads them, so its rows copy in
# unchanged: `switch_defaults`, `force` (written last), `reset_unset` / `reset_keep`, `kinds`, `rules` and
# `ribbon {force, uv}`. The named rules:
RULE_ADD_SECOND = "Base_bAddSecond"             # the S pixel shader adds it to E even with the Second off
RULE_MASK_LERP = "Dissolve_MaskLerp"            # with UseMaskTex off, lerp toward 0 (exact fold)
RULE_CHANNELS = "deprecated_base_channels"      # the two statics -> inputs
RULE_GAPS = "deprecated_gaps"                   # the undecoded cases, reported
RULE_UNBOUND_DP1 = "unbound_dp1"                # the vertex shader's DP1 default (1, 1, 1)
RULE_RIBBON_DYNAMICS = "ribbon_dynamics"        # DP0 on ribbons, Dyn Mask Offset x Mask_bClamp
RULE_RIBBON_MASK = "deprecated_ribbon_mask"     # a one-axis Mask clamp reported
RULE_MESH_DYNAMICS = "mesh_dynamics"            # a mesh renderer reads DP0.x / z and DP1.xyz only
FRAME_B = "one_set_frame_b"                     # ribbon.uv: one layer UV0 = frame B
ADD_SECOND, EMISSIVE_ADD, SECOND_SWITCH = "Base_bAddSecond", "Base_Emissive_Add", "UseSecondTex"
MASK_SWITCH, MASK_LERP, CHANNEL = "UseMaskTex", "Dissolve_MaskLerp", "Dissolve_ChannelSwitch"
R_TO_EMISSIVE = "Use R To Emissive"
R_TO_EMISSIVE_INPUTS = {"Base_bUseChannelAsEmissive": 1.0, "Base_EmissiveSwitch": (1.0, 0.0, 0.0),
                        "Base_EmissiveSwitch A": 0.0}
# Without `Use R To Emissive` the emissive channel follows the `Base Alpha Channel` mask, as the game does.
EMISSIVE_SWITCH, CHANNEL_AS_EMISSIVE = "Base_EmissiveSwitch", "Base_bUseChannelAsEmissive"
ALPHA_MASK, ALPHA_SWITCH = "Base Alpha Channel", "Base_AlphaSwitch"
MAPPED_MASKS = (ALPHA_MASK,)
UNBOUND_DP1 = {"Dyn Dissolve Offset": 1.0, "Dyn Dissolve Amount": 1.0, "Dyn Edge": 1.0}
UNBOUND_DP0 = {"Dyn Base Offset": 0.0, "Dyn Mask Offset": 0.0}
# A mesh's unbound DP0: no Base offset, full noise. A mesh never reads DP0.y / w (or DP1.w).
UNBOUND_DP0_MESH = {"Dyn Base Offset": 0.0, "Dyn Noise Mul": 1.0}
MESH_UNREAD = ("Dyn Mask Offset", "Dyn Second Offset")
# An M_SimpleEffect_MP mesh reads DP0 and DP1 whole. Unbound, DP0 is (0, 0, 1, 1) and DP1 (1, 1, 0, 1), as on
# M_AdvancedEffect_R: an assumption for this master, which has no known MI that leaves them unbound.
RULE_SIMPLE_MP = "mesh_dynamics_simple_mp"
UNBOUND_SIMPLE_MP = {"dynamic0": {"Dyn Base Offset": 0.0, "Dyn Mask Offset": 0.0,
                                  "Dyn Noise Mul": 1.0, "Dyn Second Offset": 1.0},
                     "dynamic1": {"Dyn Dissolve Amount": 1.0, "Dyn Edge": 1.0,
                                  "Dyn Dissolve Offset": 0.0, "Dyn Distortion": 1.0}}
EDGE_COLOUR = "Dissolve_EdgeColor"
BASE_CLAMP_STATIC = "Base Clamp"
MASK_OFFSET, MASK_CLAMP = "Dyn Mask Offset", "Mask_bClamp"
MASK_IMAGE = "Image Mask"
RIBBON, MESH, SPRITE = "ribbon", "mesh", "sprite"
# On M_AdvancedEffect_MP the JSON `Base_UV_Offset` is a pre-rotation add (`Base_UV_Offset PreRot`); the Simple
# masters' post-tile `Base_UV_Offset` stays 0. Routed by master.
RULE_PREROT = "base_uv_offset_prerot"
PREROT_FROM, PREROT_TO = "Base_UV_Offset", "Base_UV_Offset PreRot"
CLAMP_Y = "UseClampY"
# Switches `unhonoured_switches` reports when the chain turns them off and the group has no input.
OFF_REPORTED = ("UseBase",)
# Masters whose copies are drawn Blended, with backface culling from the MI's TwoSided and Transparency Overlap on,
# whatever render settings the template material carries.
DEPRECATED = "M_SimpleEffect_Deprecated"
BLENDED_MASTERS = (DEPRECATED, "M_Refraction_MP", "M_SimpleEffect_R", "M_AdvancedEffect_R", "M_AdvancedEffect_MP",
                   "M_AdvancedEffect_CA_MP",
                   "M_AdvancedEffect_CM",
                   "M_ES_AdvancedEffect_MP",     # the same pixel shader as Ear1; post-tile Base_UV_Offset
                   "M_SimpleEffect_Base_Ref",
                   "M_VertexAnimation_MP",
                   "M_SimpleEffect_ClampY",
                   "M_AdvancedEffect_Depth_MP",
                   "M_SubUV_MP",
                   "M_SubUV1",
                   "M_Ray_S",
                   "M_SimpleEffect_Depth_CM",    # one-sided unless TwoSided
                   "M_AdvancedEffect_Fog_MP",
                   "M_VertexAnimation_Fog_MP",   # TwoSided from the MI (ShuiMu 12001 is one-sided)
                   "M_Effect",
                   "M_SimpleEffect_CM")       # a Masked child is Dithered again by its own module


def alpha_test(ctx, material, node, material_json, where):
    """The Alpha Test panel and the material settings, from the resolved BlendMode.
    Returns the sockets it set."""
    masked = json_read.base_property(material_json, "BlendMode") == BLEND_MASKED
    switch = USE_ALPHA_TEST in node.inputs
    if not switch and CLIP not in node.inputs:
        if masked:
            ctx.report.warn("effect", "%s is Masked, but the group has no %s; drawn as the "
                                      "template's" % (where, USE_ALPHA_TEST))
        return set()
    # A group with a clip value and no switch clips by itself (a foliage master): only its value and the settings.
    if switch:
        values.set_socket(node.inputs[USE_ALPHA_TEST], masked)
    if not masked:
        return {USE_ALPHA_TEST} if switch else set()
    for socket_name, value in ((CLIP, json_read.base_property(material_json, CLIP)),
                               (CLIP_OFFSET, ALPHA_TEST_OFFSET)):
        if socket_name in node.inputs:
            values.set_socket(node.inputs[socket_name], value)
    material.surface_render_method = "DITHERED"
    material.use_backface_culling = not json_read.base_property(material_json, "TwoSided")
    material.use_transparent_shadow = True
    return {USE_ALPHA_TEST, CLIP, CLIP_OFFSET}


def row_of(master):
    return routing.master_rows().get(master) or {} if master else {}


def has_rule(master, name):
    return name in (row_of(master).get("rules") or ())


def code(ctx, kind, tag, message):
    """A report line tagged with the prototype placer's report code, as a warning or a note."""
    if kind == "note":
        ctx.report.note("effect: [%s] %s" % (tag, message))
    else:
        ctx.report.warn("effect", "[%s] %s" % (tag, message))


def missing_required(node, master):
    """The row's `requires` inputs (a list) that the copy's group lacks: a compendium older than the row."""
    wanted = row_of(master).get("requires")
    return [name for name in wanted if name not in node.inputs] if isinstance(wanted, list) else []


# The defaults the effect compendium's `NG_ES_Master` carries once its neutral-defaults install has run. A row no
# longer forces a value that equals one of these, so a group that still holds an older default is refused like one
# that lacks an input.
NEUTRAL_DEFAULTS = {"UseColorFloor": True, "UseUVInputs": True}


def stale_defaults(node):
    """The `NEUTRAL_DEFAULTS` inputs whose default on the copy's group is not the neutral one (an older compendium)."""
    tree = getattr(node, "node_tree", None)
    if tree is None or naming.strip_suffix(tree.name) != GROUP:
        return []
    have = {item.name: item.default_value for item in tree.interface.items_tree
            if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT"
            and hasattr(item, "default_value")}
    return [name for name, wanted in NEUTRAL_DEFAULTS.items()
            if name in have and abs(float(have[name]) - float(wanted)) > 1e-6]


def refused(ctx, node, master, where):
    """A group without the row's `requires` inputs, or still holding older defaults than the rows assume, is not
    filled: the copy keeps the template's values and the report says so. Returns True when refused."""
    from ..core import package
    missing = missing_required(node, master)
    if missing:
        code(ctx, "warn", "master_not_installed", "%s: %s has no %s (%s). %s is not filled; the copy keeps the "
             "template's values" % (where, GROUP, ", ".join(missing), package.OLDER_COMPENDIUM, master))
    stale = [] if missing else stale_defaults(node)
    if stale:
        code(ctx, "warn", "master_not_installed", "%s: %s still has its older defaults for %s (%s). %s is not "
             "filled; the copy keeps the template's values" % (where, GROUP, ", ".join(stale), package.OLDER_COMPENDIUM,
                                                              master))
    return bool(missing or stale)


def switch_value(master, view, name):
    """A static switch: the chain's, else the row's `switch_defaults`, else off (the masters' JSONs carry no
    switch defaults)."""
    if name in view.switches:
        return bool(view.switches[name])
    return bool((row_of(master).get("switch_defaults") or {}).get(name, False))


def forced(master, kind):
    """The row's `force`, then the renderer kind's own `<kind>.force` over it (`ribbon`; `mesh` on Deprecated,
    whose mesh pixel shader floors the colour; whether the sprite and ribbon pixel shaders floor it is not known)."""
    row = row_of(master)
    found = dict(row.get("force") or {})
    found.update(((row.get(kind) or {}) if isinstance(row.get(kind), dict) else {})
                 .get("force") or {})
    return found


def force(ctx, node, master, kind, where):
    """The forced inputs, written last (after the folds and mappings). A forced `GlobalOpacity` goes where the
    opacity is written: the fade node's input when the template feeds the master's socket from it."""
    for socket_name, value in forced(master, kind).items():
        if socket_name == OPACITY and write_opacity(node, value):
            continue
        if socket_name in node.inputs and not node.inputs[socket_name].is_linked:
            values.set_socket(node.inputs[socket_name], value)
        else:
            ctx.report.warn("effect", "%s: the map forces %s, which the group has no free input "
                                      "for" % (where, socket_name))


def reset_inputs(node, master):
    """A row's `reset_unset`: every free input to the group's interface default (the
    template carries Lupa's values), but the row's `reset_keep` (the particle colour, whose
    interface default is a 10x colour). The scene light comes first: the copy's `SceneLightColor` is linked
    to the scene's colours (`scene_colors`), so no reset or default reaches it."""
    from ..shading import scene_colors
    scene_colors.wire_tree(node.id_data)
    row = row_of(master)
    if not row.get("reset_unset") or node.node_tree is None:
        return False
    keep = set(row.get("reset_keep") or ())
    by_identifier = {s.identifier: s for s in node.inputs}
    for item in node.node_tree.interface.items_tree:
        if getattr(item, "item_type", "") != "SOCKET" or item.in_out != "INPUT":
            continue
        socket = by_identifier.get(item.identifier)
        if socket is None or socket.is_linked or socket.name in keep \
                or not hasattr(item, "default_value") \
                or not hasattr(socket, "default_value"):
            continue
        try:
            values.write(socket, item.default_value)
        except (TypeError, ValueError, AttributeError):
            pass
    from . import effect_sources
    for name, value in effect_sources.default_values().items():       # the map's own defaults, after the reset
        socket = node.inputs.get(name)
        if socket is not None and not socket.is_linked and name not in keep:
            values.set_socket(socket, value)
    return True


def fold_add_second(ctx, node, master, view, where):
    """Rule `Base_bAddSecond`: with the Second off, `Base_bAddSecond` joins
    `Base_Emissive_Add` and goes to 0."""
    if not has_rule(master, RULE_ADD_SECOND) or ADD_SECOND not in node.inputs \
            or EMISSIVE_ADD not in node.inputs or SECOND_SWITCH not in node.inputs \
            or node.inputs[SECOND_SWITCH].default_value:
        return False
    amount = float(node.inputs[ADD_SECOND].default_value)
    if amount <= 0.0:
        return False
    socket = node.inputs[EMISSIVE_ADD]
    values.write(socket, float(socket.default_value) + amount)
    values.write(node.inputs[ADD_SECOND], 0.0)
    code(ctx, "note", "fold_bAddSecond", "%s: %s %s folded into %s (Second off)"
         % (where, ADD_SECOND, round(amount, 4), EMISSIVE_ADD))
    return True


def mask_lerp_fold(ctx, node, master, where):
    """Rule `Dissolve_MaskLerp`: with UseMaskTex off, Dissolve_ChannelSwitch (and A) x (1 - ML), ML 0. With it
    on the JSON stands."""
    if not has_rule(master, RULE_MASK_LERP) or MASK_SWITCH not in node.inputs \
            or node.inputs[MASK_SWITCH].default_value or MASK_LERP not in node.inputs:
        return False
    lerp = float(node.inputs[MASK_LERP].default_value)
    if not lerp:
        return False
    keep = 1.0 - lerp
    for socket_name in (CHANNEL, CHANNEL + " A"):
        socket = node.inputs.get(socket_name)
        if socket is not None and not socket.is_linked:
            value = socket.default_value
            values.write(socket, tuple(v * keep for v in value) \
                if hasattr(value, "__len__") else value * keep)
    values.write(node.inputs[MASK_LERP], 0.0)
    code(ctx, "note", "fold_MaskLerp", "%s: %s %s folded into %s (UseMaskTex off)"
         % (where, MASK_LERP, round(lerp, 4), CHANNEL))
    return True


def static_maps(ctx, node, master, material_json, where):
    """Rule `deprecated_base_channels`: `Base Alpha Channel` -> `Base_AlphaSwitch` (+ A); `Use R To Emissive`
    on -> E from R, else E on the alpha's channel; with no alpha mask both stay the group's
    (`base_alpha_unset`)."""
    if not has_rule(master, RULE_CHANNELS):
        return
    switches = getattr(material_json, "switches", {}) or {}
    masks = getattr(material_json, "masks", {}) or {}
    mask = masks.get(ALPHA_MASK)
    if switches.get(R_TO_EMISSIVE):
        for socket_name, value in R_TO_EMISSIVE_INPUTS.items():
            if socket_name in node.inputs:
                values.set_socket(node.inputs[socket_name], value)
    elif mask is not None:
        # E follows the alpha mask: the same switch, value and A.
        for socket_name, value in ((CHANNEL_AS_EMISSIVE, 1.0),
                                   (EMISSIVE_SWITCH, tuple(float(c) for c in mask[:3])),
                                   (EMISSIVE_SWITCH + " A", float(mask[3]))):
            if socket_name in node.inputs:
                values.set_socket(node.inputs[socket_name], value)
    if mask is None:
        code(ctx, "warn", "base_alpha_unset", "%s: the chain names no %s; %s stays the group's"
             % (where, ALPHA_MASK, ALPHA_SWITCH))
    else:
        if sum(1 for c in mask if float(c)) > 1:
            code(ctx, "warn", "base_alpha_multichannel", "%s: %s %s selects several channels"
                 % (where, ALPHA_MASK, tuple(mask)))
        if ALPHA_SWITCH in node.inputs:
            values.set_socket(node.inputs[ALPHA_SWITCH], tuple(float(c) for c in mask[:3]))
        if ALPHA_SWITCH + " A" in node.inputs:
            values.set_socket(node.inputs[ALPHA_SWITCH + " A"], float(mask[3]))
    for other in sorted(set(masks) - set(MAPPED_MASKS)):
        code(ctx, "warn", "static_mask_unmapped", "%s: the static mask %s %s has no rule, not "
             "mapped" % (where, other, tuple(masks[other])))


def unhonoured_switches(ctx, node, view, where, master=None):
    """Switches the chain turns on that the group has no input for (a static the rules map is
    not one of them)."""
    mapped = (R_TO_EMISSIVE,) if has_rule(master, RULE_CHANNELS) else ()
    from . import masters as hooks
    for module in hooks.modules(hooks.HONOURED):
        mapped += module.honoured(master)
    lost = sorted(k for k, on in view.switches.items()
                  if on and k not in node.inputs and k not in mapped)
    if lost:
        code(ctx, "warn", "switches_not_in_group", "%s: the chain turns on %s; NG_ES_Master has "
             "no input for it, so it is not honoured" % (where, ", ".join(lost)))
    # The one off case worth saying: `UseBase` false drops the Base layer in the game, and NG_ES_Master always
    # draws it.
    off = [k for k in OFF_REPORTED if view.switches.get(k) is False and k not in node.inputs and k not in mapped]
    if off:
        code(ctx, "warn", "switch_off_not_in_group", "%s: the chain turns off %s; NG_ES_Master has no input for it "
             "and draws it anyway" % (where, ", ".join(off)))
    return lost


def gaps(ctx, node, master, view, where, kind=MESH):
    """Rule `deprecated_gaps`: reports Base_bClamp per vertex in a sprite / ribbon (a mesh clamps per pixel,
    exact) and Base frame B on UV1; on a mesh also a UV switch past UV1, noise without the `Base Clamp`
    static and the mesh Mask path."""
    if not has_rule(master, RULE_GAPS):
        return
    if kind == MESH:
        mesh_gaps(ctx, node, view, where)
    tile = tuple(view.colors.get("Base_UV") or (1.0, 1.0, 0.0, 0.0))
    rotation = float(view.scalars.get("Base_Rotation") or 0.0)
    if kind != MESH and float(view.scalars.get("Base_bClamp") or 0.0) and (
            rotation or abs(tile[0]) > 1.0 or abs(tile[1]) > 1.0):
        code(ctx, "warn", "G1_base_bClamp", "%s: Base_bClamp with Base rotation %s / tiling %s: "
             "the game clamps per vertex, NG_ES_Master per pixel (not exact)"
             % (where, round(rotation, 4), tuple(round(t, 4) for t in tile[:2])))
    switch = node.inputs.get("Base_UVSwitch G")
    if switch is not None and switch.default_value:
        code(ctx, "warn", "G3_base_uvswitch", "%s: Base on UV1: the game's frame B is frame A + "
             "(0, 1), NG_ES_Master's UV1 is UV0" % where)


def mesh_gaps(ctx, node, view, where):
    """What the rebuilt mesh draw does not cover."""
    far = sorted(key for key in UV_SWITCHES if view.colors.get(key) is not None and any(
        abs(float(v)) > 1e-6 for v in tuple(view.colors[key])[2:4]))
    if far:
        code(ctx, "warn", "G8_uv2", "%s: %s select(s) UV2 or above, not supported for meshes"
             % (where, ", ".join(far)))
    noise = node.inputs.get("UseNoise")
    if noise is not None and noise.default_value and not view.switches.get(BASE_CLAMP_STATIC):
        code(ctx, "warn", "A3_base_clamp_unset", "%s: UseNoise on without the static %s: the "
             "noise-before-clamp order is only rebuilt with it on" % (where, BASE_CLAMP_STATIC))
    mask = node.inputs.get(MASK_SWITCH)
    if mask is not None and mask.default_value:
        code(ctx, "warn", "G9_mesh_mask", "%s: a mesh with UseMaskTex on: the mesh Mask path is "
             "not supported" % where)


def colour_floor(ctx, node, master, kind, unbound, where):
    """Report a mesh with DP1 bound and a non-black `Dissolve_EdgeColor` on a master with the gaps rule: the game
    floors the edge colour at 0 and the group does not, so a negative `Dyn Edge` renders differently. Returns
    whether it reported."""
    if kind != MESH or unbound is None or "dynamic1" in unbound \
            or not has_rule(master, RULE_GAPS) or EDGE_COLOUR not in node.inputs \
            or forced(master, kind).get("UseColorFloor"):
        return False                # not a bound-DP1 mesh with an edge colour, or the floor is built: no report
    colour = tuple(node.inputs[EDGE_COLOUR].default_value)[:3]
    if not any(abs(float(c)) > 1e-6 for c in colour):
        return False
    code(ctx, "warn", "G3_colour_floor", "%s: DP1 bound and %s %s: max(C, 0) is not built"
         % (where, EDGE_COLOUR, tuple(round(float(c), 4) for c in colour)))
    return True


def blended(material, master, material_json):
    """Blended, culling from TwoSided, Transparency Overlap on."""
    if routing.canonical_master(master) not in BLENDED_MASTERS:
        return
    material.surface_render_method = "BLENDED"
    material.use_backface_culling = not json_read.base_property(material_json, "TwoSided")
    material.use_transparency_overlap = True


def permutation(ctx, master, kind, where):
    """`kinds`: a renderer kind the row does not cover is placed and reported."""
    kinds = row_of(master).get("kinds")
    if kinds and kind not in kinds:
        code(ctx, "warn", "kind_not_decoded", "%s: %s drawn as a %s; only %s rebuilt, not "
             "verified" % (where, master, kind, " / ".join(kinds)))


def unbound_inputs(ctx, node, master, unbound, kind, where):
    """Rules `unbound_dp1` (DP1 -> 1, 1, 1), `ribbon_dynamics` (a ribbon's DP0 -> 0, 0),
    `mesh_dynamics` (a mesh's DP0.x 0, DP0.z 1) and `mesh_dynamics_simple_mp` (a mesh's DP0 0, 0,
    1, 1, DP1 1, 1, 0, 1): a renderer's unbound dynamic parameters."""
    wanted = {}
    if "dynamic1" in (unbound or ()) and has_rule(master, RULE_UNBOUND_DP1):
        wanted.update(UNBOUND_DP1)
    if "dynamic0" in (unbound or ()) and kind == RIBBON and has_rule(master, RULE_RIBBON_DYNAMICS):
        wanted.update(UNBOUND_DP0)
    if "dynamic0" in (unbound or ()) and kind == MESH and has_rule(master, RULE_MESH_DYNAMICS):
        wanted.update(UNBOUND_DP0_MESH)
    if kind == MESH and has_rule(master, RULE_SIMPLE_MP):
        for key in [k for k in UNBOUND_SIMPLE_MP if k in (unbound or ())]:
            wanted.update(UNBOUND_SIMPLE_MP[key])
    done = []
    for socket_name, value in wanted.items():
        socket = node.inputs.get(socket_name)
        if socket is not None and not socket.is_linked:
            values.set_socket(socket, value)
            done.append(socket_name)
    if done:
        ctx.report.note("effect: %s: %s unbound, %s written"
                        % (where, ", ".join(sorted(unbound)), ", ".join(done)))
    return done


def particle_rules(node, master, kind, particle, series, ages=None):
    """Rule `ribbon_dynamics`: on a ribbon, `Dyn Mask Offset` = `Mask_bClamp` x DP0.y. Rule `mesh_dynamics`: a
    mesh does not read DP0.y / w, so those values are dropped. Applied to the values, the keys and the stored ages
    (which the remove operator reads), changed in place.
    An input the row forces is not a particle value: it is dropped, so the force holds after the particle write
    (`M_VertexAnimation_ScreenCapture`'s ParticleColor (1, 1, 1, 1))."""
    forced_names = set(forced(master, kind))
    for store in (particle, series, ages):
        for key in [k for k in (store or {}) if (k[0] if isinstance(k, tuple) else k) in forced_names]:
            del store[key]
    if kind == MESH and has_rule(master, RULE_MESH_DYNAMICS):
        for store in (particle, series, ages):
            for key in [k for k in (store or {})
                        if (k[0] if isinstance(k, tuple) else k) in MESH_UNREAD]:
                del store[key]
        return
    if kind != RIBBON or not has_rule(master, RULE_RIBBON_DYNAMICS) or node is None \
            or MASK_CLAMP not in node.inputs:
        return
    factor = float(node.inputs[MASK_CLAMP].default_value)
    if factor == 1.0:
        return
    if particle and MASK_OFFSET in particle:
        particle[MASK_OFFSET] = float(particle[MASK_OFFSET]) * factor
    for key in [k for k in (series or {}) if k[0] == MASK_OFFSET]:
        series[key] = [(age, float(v) * factor) for age, v in series[key]]
    for key in [k for k in (ages or {}) if k[0] == MASK_OFFSET]:
        stored = ages[key]
        ages[key] = {"spawn": None if stored.get("spawn") is None
                     else float(stored["spawn"]) * factor,
                     "ages": [None if v is None else float(v) * factor
                              for v in stored.get("ages") or []]}


def second_uv(obj, master):
    """A mesh drawn with a `mesh` row reads two UV sets; with only `UV0` the second, `UV1`,
    is a copy of it (UV0 stays the active render layer)."""
    if MESH not in (row_of(master).get("kinds") or ()) or getattr(obj, "type", "") != "MESH":
        return False
    layers = obj.data.uv_layers
    first = layers.get("UV0")
    if first is None or layers.get("UV1") is not None:
        return False
    import numpy
    uvs = numpy.empty(len(first.data) * 2, dtype=numpy.float32)
    first.data.foreach_get("uv", uvs)
    render = next((layer.name for layer in layers if layer.active_render), None)
    active = layers.active.name if layers.active else None
    made = layers.new(name="UV1", do_init=False)
    if made is None:
        return False                    # the mesh already has the most UV maps Blender allows
    made.data.foreach_set("uv", uvs)
    if render:
        layers[render].active_render = True
    if active:
        layers.active = layers[active]
    return True


def frame_b(master):
    """`ribbon.uv`: the row asks for one UV layer = frame B."""
    return (row_of(master).get("ribbon") or {}).get("uv") == FRAME_B


def two_sets(master):
    """`ribbon.uv` `two_sets`: UV0 frame A, UV1 frame B (opt-in per row)."""
    return (row_of(master).get("ribbon") or {}).get("uv") == "two_sets"


def clamped_mask(ctx, material, master, where):
    """Rule `deprecated_ribbon_mask`: the Mask is sampled Repeat; a texture JSON that clamps an axis is reported
    with its edge texels (black: exact)."""
    from . import model_effects
    if not has_rule(master, RULE_RIBBON_MASK):
        return
    node = model_effects.image_node_named(material, MASK_IMAGE)
    image = getattr(node, "image", None)
    path = paths.to_path(image.filepath_from_user()) if image is not None and image.filepath \
        else None
    data = json_read.load(path.with_suffix(".json")) if path is not None else None
    entry = next((e for e in data if isinstance(e, dict) and isinstance(e.get("Properties"), dict)),
                 None) if isinstance(data, list) else None
    if entry is None:
        return
    properties = entry["Properties"]
    axes = [a for a in ("X", "Y") if properties.get("Address" + a) == "TA_Clamp"]
    if not axes or not image.size[0] or not image.size[1]:
        return
    import numpy
    width, height = image.size
    pixels = numpy.empty(width * height * 4, dtype=numpy.float32)
    image.pixels.foreach_get(pixels)
    rgb = pixels.reshape(height, width, 4)[:, :, :3]
    edge = {"X": max(float(rgb[:, 0].max()), float(rgb[:, -1].max())),
            "Y": max(float(rgb[0].max()), float(rgb[-1].max()))}
    lit = [a for a in axes if edge[a] > 1.0 / 255.0]
    message = "%s: Mask %s clamps %s, max edge texel %s; sampled Repeat%s" % (
        where, image.name, "/".join({"X": "U", "Y": "V"}[a] for a in axes),
        ", ".join("%s %.4f" % ({"X": "U", "Y": "V"}[a], edge[a]) for a in axes),
        ", not exact there" if lit else " (black edges: exact)")
    code(ctx, "warn" if lit else "note", "mask_one_axis_clamp", message)


def route_prerot(ctx, node, master, offset, where):
    """Rule `base_uv_offset_prerot`: `offset` (the JSON's or a bound value) into the pre-rotation input, the
    post-tile one 0, only on a copy whose `UseClampY` is on (in the game `MF_TextureUV_ClampY` adds before the
    rotation, `MF_TextureUV` after the tile). The copy's own input is
    the resolved static: the fill writes the switches first, and a bound value has no chain view.
    Returns True when routed."""
    if not has_rule(master, RULE_PREROT) or offset is None:
        return False
    clamp = node.inputs.get(CLAMP_Y)
    if clamp is not None and not clamp.default_value:
        if any(abs(float(v)) > 1e-9 for v in tuple(offset)[:3]):
            code(ctx, "note", "prerot_skipped_no_clampy", "%s: UseClampY off, so Base_UV_Offset %s stays post-tile"
                 % (where, tuple(round(float(v), 6) for v in tuple(offset)[:3])))
        return False
    if PREROT_TO not in node.inputs or PREROT_FROM not in node.inputs:
        code(ctx, "warn", "prerot_missing", "%s: %s has no %s; Base_UV_Offset stays post-tile"
             % (where, GROUP, PREROT_TO))
        return False
    values.set_socket(node.inputs[PREROT_TO], tuple(offset)[:3])
    values.set_socket(node.inputs[PREROT_FROM], (0.0, 0.0, 0.0))
    return True


COMPONENT_W = ".w"          # a key_map key ending so: the 4th component of the JSON vector, into a Float input


def key_map_xyz(row, socket_name):
    """Does the row's key map write x, y, z into this Vector input? `key_map_xyz` true: every Vector input; a list:
    the inputs named. Otherwise a Vector input takes (x, y, 0), the UV offsets' form."""
    wanted = row.get("key_map_xyz")
    return wanted is True or (isinstance(wanted, list) and socket_name in wanted)


def key_map(ctx, node, master, view, where):
    """A row's `key_map` {input: JSON key}: a leaf key that fills an input of another name (`Base_UV_Offset_ClampY` ->
    `Base_UV_Offset PreRot`). A key the chain does not set leaves the input as it is. A key ending in `.w` fills a Float
    input with the 4th component of that JSON vector. A Vector input takes (x, y, 0) unless the row asks for x, y, z
    (`key_map_xyz`); a colour input takes r, g, b with alpha 1, as the by-name fill writes colours."""
    row = row_of(master)
    for socket_name, key in (row.get("key_map") or {}).items():
        component = None
        if key.endswith(COMPONENT_W):
            key, component = key[:-len(COMPONENT_W)], 3
        value = view.colors.get(key, view.scalars.get(key))
        if value is None:
            continue
        socket = node.inputs.get(socket_name)
        if socket is None or socket.is_linked:
            code(ctx, "warn", "key_map_missing", "%s: %s has no free input %s for %s" % (where, GROUP, socket_name, key))
            continue
        if component is not None:
            if not isinstance(value, (tuple, list)) or len(value) <= component:
                code(ctx, "warn", "key_map_component", "%s: %s is not a vector with a component %d for %s"
                     % (where, key, component, socket_name))
                continue
            value = float(value[component])
        elif socket.type == "VECTOR" and isinstance(value, (tuple, list)):
            count = 3 if key_map_xyz(row, socket_name) else 2
            value = (tuple(float(v) for v in tuple(value)[:count]) + (0.0,) * 3)[:3]
        elif socket.type == "RGBA" and isinstance(value, (tuple, list)):
            value = tuple(float(v) for v in tuple(value)[:3]) + (1.0,)
        values.set_socket(socket, value)


def verified_leaf(ctx, master, material_json, where):
    """A row's `verified_leaves`: any other leaf is built by their rules, unverified (noted)."""
    leaves = row_of(master).get("verified_leaves")
    name = getattr(material_json, "material", None)
    if leaves and name not in leaves:
        code(ctx, "note", "value_set_unverified", "%s: %s is built by the rules of the verified leaves (%s); not checked "
             "against the game" % (where, name, ", ".join(leaves)))


def after_fill(ctx, material, node, master, view, material_json, where, kind):
    """What follows the by-name values, the same for placed and model copies. The row's forced inputs go in after
    the routing and folds; the checks that must see the forced values (screen fade, centre fade, the ClampY and
    effect-fog reports) run after them."""
    route_prerot(ctx, node, master, view.colors.get(PREROT_FROM), where)
    key_map(ctx, node, master, view, where)
    verified_leaf(ctx, master, material_json, where)
    fold_add_second(ctx, node, master, view, where)
    mask_lerp_fold(ctx, node, master, where)
    static_maps(ctx, node, master, material_json, where)
    unhonoured_switches(ctx, node, view, where, master)
    gaps(ctx, node, master, view, where, kind)
    blended(material, master, material_json)
    permutation(ctx, master, kind, where)
    from .masters import advanced_cm
    advanced_cm.route_uv(ctx, node, master, view, where)
    advanced_cm.add_mix(ctx, node, master, where)
    from .masters import refraction_mp
    refraction_mp.gaps(ctx, node, master, view, material_json, where)
    route_opacity(ctx, node, view, where)
    from .masters import depth_fade
    depth_fade.apply(ctx, material, node, master, view, material_json, where)
    from .masters import vafog
    vafog.after_fill(ctx, material, node, master, view, material_json, where)
    fold_dither(ctx, node, view, where)
    from .masters import simpleeffect_r
    simpleeffect_r.reports(ctx, node, master, view, material_json, where)
    from .masters import advancedeffect_r
    advancedeffect_r.reports(ctx, node, master, view, material_json, where)
    from .masters import m_effect
    m_effect.after_fill(ctx, material, node, master, view, material_json, where)
    from .masters import screen_capture
    screen_capture.after_fill(ctx, material, node, master, view, material_json, where)
    from .masters import simple_cm
    simple_cm.after_fill(ctx, material, node, master, view, material_json, where)
    from .masters import fordragon
    fordragon.after_fill(ctx, material, node, master, view, material_json, where)
    from .masters import foliage_vat
    foliage_vat.after_fill(ctx, material, node, master, view, material_json, where)
    from .masters import volume_cloud
    volume_cloud.after_fill(ctx, material, node, master, view, material_json, where)
    from .masters import chromatic
    chromatic.after_fill(ctx, material, node, master, view, material_json, where)
    force(ctx, node, master, kind, where)
    simple_cm.reports_after_force(ctx, node, master, where)
    screen_fade_zero(ctx, node, where)          # after the force, else the material is invisible
    centre_fade_live(ctx, node, master, where)
    from .masters import clampy
    clampy.reports(ctx, master, material_json, where)
    from . import effect_fog
    effect_fog.master_checks(ctx, master, view, where)


ADVANCED_S, CENTRE_INTENSITY = "M_AdvancedEffect_S", "Opacity_CenterIntensity"


def centre_fade_live(ctx, node, master, where):
    """`M_AdvancedEffect_S` forces `UseCenterFade` on, an identity at strength 0 (the strength both reference MIs
    use); a non-zero `Opacity_CenterIntensity` draws a centre fade that has not been checked against the game."""
    if master != ADVANCED_S or CENTRE_INTENSITY not in node.inputs \
            or node.inputs[CENTRE_INTENSITY].is_linked:
        return False
    value = float(node.inputs[CENTRE_INTENSITY].default_value)
    if abs(value) <= 1e-6:
        return False
    code(ctx, "warn", "center_fade_live", "%s: Opacity_CenterIntensity %s -- the centre fade is live; "
         "it is rebuilt at strength 0 only" % (where, round(value, 5)))
    return True


DITHER, USE_DITHER, OPACITY = "E_Dither_DitherValue", "E_Dither_UseDither", "GlobalOpacity"
NO_FADE, FADE_DISTANCE = "NoScreenFade", "ScreenFadeDistance"
# The template's `Group > GlobalOpacity` is fed by the `NG_ES_SceneDepthFade` node; the opacity goes on that
# node's input. Found by node group, never by node name (the template's nodes are hand-named).
FADE_GROUP, DEPTH_GROUP = "NG_ES_SceneDepthFade", "NG_ES_SceneDepth"
# The mesh-select node passes the fade's opacity on to the master's GlobalOpacity.
PASS_THROUGH_GROUP, PASS_THROUGH_INPUT = "NG_ES_MeshSelect", "GlobalOpacity In"
# `center_circle_mask` (M_VertexAnimation_Fog_MP) puts its group between the mesh select and the master: passed on too.
PASS_THROUGH_MORE = ("NG_ES_CenterCircleMask",)


def fade_node(node):
    """The `NG_ES_SceneDepthFade` node feeding `node`'s `GlobalOpacity`, or None (a template without one: the
    opacity goes on the master's own socket). The mesh-select node sits between them in the template: its
    `GlobalOpacity In` is followed."""
    socket = node.inputs.get(OPACITY) if node is not None else None
    for _hop in range(2 + len(PASS_THROUGH_MORE)):
        if socket is None or not socket.is_linked:
            return None
        source = reroute.source_node(socket)
        tree = getattr(source, "node_tree", None)
        name = naming.strip_suffix(tree.name) if tree is not None else None
        if name == FADE_GROUP:
            return source
        if name != PASS_THROUGH_GROUP and name not in PASS_THROUGH_MORE:
            return None
        socket = source.inputs.get(PASS_THROUGH_INPUT)
    return None


def opacity_socket(node):
    """Where `GlobalOpacity` is written: the fade node's input, else the master's."""
    fade = fade_node(node)
    return fade.inputs.get(OPACITY) if fade is not None else (
        node.inputs.get(OPACITY) if node is not None else None)


def write_opacity(node, value):
    socket = opacity_socket(node)
    if socket is None or socket.is_linked:
        return False
    values.set_socket(socket, float(value))
    return True


def route_opacity(ctx, node, view, where):
    """The chain's `GlobalOpacity` onto the fade node (the by-name fill skips the master's
    linked socket); without one, the fill already wrote it."""
    fade = fade_node(node)
    if fade is None:
        return False
    if OPACITY in view.scalars:
        write_opacity(node, view.scalars[OPACITY])
    return True


def fold_dither(ctx, node, view, where):
    """The game's lerp(x, x D, U) is x lerp(1, D, U) where the group
    multiplies by `GlobalOpacity`: GlobalOpacity x= 1 + (E_Dither_DitherValue - 1) x
    E_Dither_UseDither, when the chain carries either key. The fold is exact."""
    socket = opacity_socket(node)                   # the fade node's when it feeds it
    if socket is None or socket.is_linked or (DITHER not in view.scalars
                                              and USE_DITHER not in view.scalars):
        return False
    dither = float(view.scalars.get(DITHER, 1.0))
    use = float(view.scalars.get(USE_DITHER, 0.0))
    values.write(socket, float(socket.default_value) * (1.0 + (dither - 1.0) * use))
    code(ctx, "note", "dither_fold", "%s: E_Dither (value %s, use %s) folded into GlobalOpacity %s"
         % (where, round(dither, 6), round(use, 6), round(float(socket.default_value), 6)))
    return True


def screen_fade_zero(ctx, node, where):
    """Every ES master: with `ScreenFadeDistance` 0 the game's sat(d / 0) is
    1, Blender's divide gives 0 and the material vanishes; `NoScreenFade` on is exact."""
    if FADE_DISTANCE not in node.inputs or NO_FADE not in node.inputs \
            or float(node.inputs[FADE_DISTANCE].default_value) != 0.0 \
            or node.inputs[NO_FADE].default_value:
        return False
    values.write(node.inputs[NO_FADE], True)
    code(ctx, "note", "screen_fade_zero", "%s: ScreenFadeDistance 0: NoScreenFade on" % where)
    return True


def uv_switches(ctx, node, view, where):
    """One-hot TEXCOORD switches onto the group's two-input selectors. Returns every selector socket handled: the
    ones set, and the ones left at the template's value with a warning because the switch was not one-hot."""
    done = set()
    for key, socket_name in UV_SWITCHES.items():
        value = view.colors.get(key)
        if value is None or socket_name not in node.inputs:
            continue
        hot = [i for i, v in enumerate(tuple(value)[:4]) if abs(v) > 1e-6]
        if len(hot) == 1 and abs(value[hot[0]] - 1.0) < 1e-6 and hot[0] in UV_INDEX:
            values.set_socket(node.inputs[socket_name], UV_INDEX[hot[0]])
        else:
            ctx.report.warn("effect", "%s: %s %s is not one-hot on TEXCOORD0 or 2, so %s keeps "
                                      "the template's" % (where, key, tuple(value), socket_name))
        done.add(socket_name)
    return done
