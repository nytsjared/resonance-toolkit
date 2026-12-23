"""`M_AdvancedEffect_CM`: UseAllUV routing, add-mix and the Dissolve_UseGradient relink.

The rules of the map row, for a placed copy and a model copy alike:

* `uvswitch_routing` -- `UseAllUV` off or unset: only `.G` of each switch counts, lerp(UV0, UV1, G) with
  `UV Map UV0` = `UV0`, `UV Map UV1` = `UV1`; the CM, MP and Fog_MP rows carry this rule.
* `UseAllUV` on, any master on `NG_ES_Master`: each layer's UV is dot(`*_UVSwitch`, (UV0..UV3)), which the group
  computes itself (it reads the mesh's UV1..UV3; UV0 through its `UV0` input). Each `*_UVSwitch` is written whole
  (`X` / `X A`). On a `uvswitch_routing` master the two-set recipe is still written where it fits (`two_set`: the
  UV Map nodes and the `G` selectors; with `uvswitch_keep_uv0` UV0 stays on `UV Map UV0`); the four-way result does
  not depend on it. Elsewhere the UV Map nodes are left as the template or the master's module set them. A group without its own
  mesh UV1..UV3 (an older compendium, which takes `UV2` / `UV3` as inputs) gets them from the add-on instead
  (`older_compendium`, noted `uvswitch_older_compendium`).
* `addmix_from_bAddSecond` -- `Base_bAddSecond` != 0 with `UseSecondTex` on: `UseAddMix` on (the game's shader mixes
  lerp(R S, R + S, bAddSecond)).
* `dissolve_gradient_relink` -- `Dissolve_UseGradient` on: in `Main Textures`, `Closure Input > Dissolve UV`
  feeds `Closure Output > Dissolve Tex` directly, the two `Image Dissolve` links go, the image is emptied,
  `Dissolve_ChannelSwitch` (1, 0, 0) / A 0; `UseDissolve` stays on. A material-level link, not a group switch.
* Every UV Map node's layer must exist on the mesh; a missing one is reported `uv_layer_missing` (never a quiet
  fall back to UV0: a missing layer reads (0, 0) on every pixel).
"""

from .. import row_engine
from ...shading import values
from ...core import reroute

RULE_UV = "uvswitch_routing"
RULE_KEEP_UV0 = "uvswitch_keep_uv0"
RULE_ADDMIX = "addmix_from_bAddSecond"
RULE_GRADIENT = "dissolve_gradient_relink"
ALL_UV, GRADIENT = "UseAllUV", "Dissolve_UseGradient"
OLD_INPUTS = ("UV2", "UV3")       # an older compendium takes the mesh's UV2 / UV3 as group inputs
LAYERS = (("Noise_UVSwitch", "UVSwitch"), ("Second_UVSwitch", "Second_UVSwitch G"),
          ("Base_UVSwitch", "Base_UVSwitch G"), ("Dissolve_UVSwitch", "Dissolve_UVSwitch G"),
          ("Mask_UVSwitch", "Mask_UVSwitch G"))
DISSOLVE_UV, DISSOLVE_TEX = "Dissolve UV", "Dissolve Tex"


def honoured(master):
    """The statics this master's rules honour without a group input (not `switches_not_in_group`)."""
    return tuple(switch for rule, switch in ((RULE_UV, ALL_UV), (RULE_GRADIENT, GRADIENT))
                 if row_engine.has_rule(master, rule))


def uv_node(node, socket_name):
    socket = node.inputs.get(socket_name)
    source = reroute.source_node(socket)
    return source if source is not None and source.type == "UVMAP" else None


def write_switches(ctx, node, view, where):
    """`UseAllUV` on: every `*_UVSwitch` whole (`X` / `X A`); the group sums the mesh's four UV sets. Returns True."""
    picked = []
    for key, _selector in LAYERS:
        if key not in node.inputs or key + " A" not in node.inputs:
            continue
        vector = tuple(float(v) for v in tuple(view.colors.get(key) or (1.0, 0.0, 0.0, 0.0))[:4])
        vector = (vector + (0.0,) * 4)[:4]
        values.set_socket(node.inputs[key], vector[:3])
        values.set_socket(node.inputs[key + " A"], vector[3])
        picked.append("%s %s" % (key.split("_")[0], "+".join(
            "UV%d" % i if abs(w - 1.0) < 1e-6 else "%gxUV%d" % (round(w, 4), i)
            for i, w in enumerate(vector) if abs(w) > 1e-6) or "none"))
    row_engine.code(ctx, "note", "uvswitch_four_way", "%s: UseAllUV -- the group's four-way pick, %s"
                    % (where, ", ".join(picked)))
    return True


def two_set(node, master, view):
    """`UseAllUV` with at most two distinct one-hot sets on a `uvswitch_routing` master: the lower set on `UV Map UV0`,
    the other on `UV Map UV1`, `*_UVSwitch G` 1 for the layers on the second (`uvswitch_keep_uv0`: `UV Map UV0` stays
    UV0). The master's own two-set recipe: with the group reading the mesh's UV1..UV3 itself the four-way result does
    not depend on it (no layer weights a set that is not one of the two, and slot 0 is UV0 or unweighted). Returns
    False where the switches have more sets or weights."""
    vectors = {key: tuple(float(v) for v in tuple(view.colors[key])[:4]) + (0.0,) * 4
               for key, _socket in LAYERS if view.colors.get(key) is not None}
    sets = {}
    for key, vector in vectors.items():
        hot = [i for i, v in enumerate(vector[:4]) if abs(v) > 1e-6]
        if len(hot) != 1 or abs(vector[hot[0]] - 1.0) > 1e-6:
            return False
        sets[key] = hot[0]
    distinct = sorted(set(sets.values()))
    if len(distinct) > 2:
        return False
    low = distinct[0] if distinct else 0
    high = distinct[1] if len(distinct) > 1 else None
    if high is None and low != 0 and row_engine.has_rule(master, RULE_KEEP_UV0):
        low, high = 0, low
    first, second = uv_node(node, "UV0"), uv_node(node, "UV1")
    if first is not None:
        first.uv_map = "UV%d" % low
    if second is not None and high is not None:
        second.uv_map = "UV%d" % high
        second.label = "UV Map UV%d" % high         # the label names the set it reads
    for key, socket_name in LAYERS:
        if key in sets and socket_name in node.inputs:
            values.set_socket(node.inputs[socket_name], 1.0 if sets[key] == high else 0.0)
    if "UseUVInputs" in node.inputs:
        node.inputs["UseUVInputs"].default_value = True
    return True


def older_compendium(ctx, node, master, view, where):
    """`UseAllUV` on a compendium whose `NG_ES_Master` takes the mesh's UV2 / UV3 as inputs (before it read them
    itself): the master's two-set recipe with the group's `UseAllUV` off where it fits (its own pick would read the
    unlinked UV2 / UV3 as (0, 0)); else the mesh's UV0..UV3 linked into `UV0`..`UV3` for the group's own pick, the
    switches whole. Reported `uvswitch_older_compendium`. Returns True."""
    row_engine.code(ctx, "note", "uvswitch_older_compendium", "%s: UseAllUV -- this compendium's NG_ES_Master takes "
                    "UV2 / UV3 as inputs; the add-on links them (an updated compendium reads them itself)" % where)
    if row_engine.has_rule(master, RULE_UV) and two_set(node, master, view):
        values.set_socket(node.inputs[ALL_UV], False)
        return True
    tree = node.id_data
    for index, name in enumerate(("UV0", "UV1") + OLD_INPUTS):
        socket = node.inputs.get(name)
        if socket is None:
            continue
        source = reroute.source_node(socket)
        if source is None or source.type != "UVMAP":
            source = tree.nodes.new("ShaderNodeUVMap")
            source.location = (node.location.x - 400.0, node.location.y - 200.0 * index)
            tree.links.new(source.outputs["UV"], socket)
        source.uv_map = name
        source.name = source.label = "UV Map " + name
    if "UseUVInputs" in node.inputs:
        values.set_socket(node.inputs["UseUVInputs"], True)
    return write_switches(ctx, node, view, where)


def route_uv(ctx, node, master, view, where):
    """Route each layer's UV switch onto the group. Returns True when anything was written."""
    if view.switches.get(ALL_UV) and ALL_UV in node.inputs:
        from . import fordragon
        if fordragon.handles(master):
            return False                            # its own module writes the switches and the UV maps
        if any(name in node.inputs for name in OLD_INPUTS):
            return older_compendium(ctx, node, master, view, where)
        if row_engine.has_rule(master, RULE_UV):
            two_set(node, master, view)
        return write_switches(ctx, node, view, where)
    if view.switches.get(ALL_UV) or not row_engine.has_rule(master, RULE_UV):
        return False
    vectors = {key: tuple(float(v) for v in tuple(view.colors[key])[:4]) + (0.0,) * 4
               for key, _socket in LAYERS if view.colors.get(key) is not None}
    first, second = uv_node(node, "UV0"), uv_node(node, "UV1")
    # UseAllUV off: lerp(UV0, UV1, G) -- the 4-vector beyond G is not read.
    if first is not None:
        first.uv_map = "UV0"
    if second is not None:
        second.uv_map = "UV1"
    for key, socket_name in LAYERS:
        if key in vectors and socket_name in node.inputs:
            values.set_socket(node.inputs[socket_name], vectors[key][1])
    return True


def add_mix(ctx, node, master, where):
    """Turn `UseAddMix` on when the Second texture is added (`Base_bAddSecond` != 0). Returns True when set."""
    if not row_engine.has_rule(master, RULE_ADDMIX) or "UseAddMix" not in node.inputs:
        return False
    second = node.inputs.get(row_engine.SECOND_SWITCH)
    amount = node.inputs.get(row_engine.ADD_SECOND)
    if second is None or not second.default_value or amount is None \
            or abs(float(amount.default_value)) < 1e-9:
        return False
    node.inputs["UseAddMix"].default_value = True
    row_engine.code(ctx, "note", "addmix", "%s: Base_bAddSecond %s with the Second on: UseAddMix on"
                    % (where, round(float(amount.default_value), 4)))
    return True


def gradient_relink(ctx, material, master, view, where):
    """Feed the Dissolve UV straight into the Dissolve texture input; runs after the images. Returns True when
    relinked."""
    if not row_engine.has_rule(master, RULE_GRADIENT) or not view.switches.get(GRADIENT):
        return False
    tree = material.node_tree
    source = next((n for n in tree.nodes if n.bl_idname == "NodeClosureInput"
                   and n.outputs.get(DISSOLVE_UV) is not None), None)
    target = next((n for n in tree.nodes if n.bl_idname == "NodeClosureOutput"
                   and n.inputs.get(DISSOLVE_TEX) is not None), None)
    if source is None or target is None:
        row_engine.code(ctx, "warn", "gradient_relink_missing", "%s: Dissolve_UseGradient, but the "
                        "template has no %s / %s closure item" % (where, DISSOLVE_UV, DISSOLVE_TEX))
        return False
    fetched = set()
    for socket_name in (DISSOLVE_TEX, DISSOLVE_TEX + " A"):
        socket = target.inputs.get(socket_name)
        for link in reroute.links_into(socket) if socket is not None else ():
            if link.from_node.type == "TEX_IMAGE":
                fetched.add(link.from_node.name)
        if socket is not None:
            reroute.unlink(tree, socket)
    tree.links.new(source.outputs[DISSOLVE_UV], target.inputs[DISSOLVE_TEX])
    for name in fetched:                # `Image Dissolve.001` in the template: no image
        tree.nodes[name].image = None
    node = values.group_node(material, row_engine.GROUP)
    if node is not None:
        for socket_name, value in ((row_engine.CHANNEL, (1.0, 0.0, 0.0)), (row_engine.CHANNEL + " A", 0.0)):
            if socket_name in node.inputs:
                values.set_socket(node.inputs[socket_name], value)
    row_engine.code(ctx, "note", "dissolve_gradient", "%s: Dissolve_UseGradient -- Dissolve UV feeds "
                    "Dissolve Tex, no Dissolve image, channel (1, 0, 0) / 0" % where)
    return True


def check_layers(ctx, material, master, objects, where):
    """Report every UV Map node's layer missing from a mesh that wears the material (routed masters, and the
    `base_ref` rows: the ring reads UV0 and UV1)."""
    if not (row_engine.has_rule(master, RULE_UV) or row_engine.has_rule(master, "base_ref")):
        return
    maps = [n for n in material.node_tree.nodes if n.type == "UVMAP" and n.uv_map]
    for obj in objects:
        if obj is None or obj.type != "MESH":
            continue
        layers = obj.data.uv_layers
        for uv in maps:
            if layers.get(uv.uv_map) is None:
                row_engine.code(ctx, "warn", "uv_layer_missing", "%s: %s reads %s, which %s does not "
                                "have (it reads (0, 0) there)" % (where, uv.name, uv.uv_map, obj.name))


def after_images(ctx, material, master, view, objects, where):
    """What needs the images in place first: the gradient relink, then the UV layer check (a placed copy is checked
    per object in `effect_materials.assign_materials`: copies are shared)."""
    gradient_relink(ctx, material, master, view, where)
    check_layers(ctx, material, master, objects, where)
