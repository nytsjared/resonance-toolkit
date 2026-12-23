"""An effect block's look controls: Intensity, Tint and Opacity, one value each for the whole block.

Each master row may carry an `artist` map (`data/master_map.json`): for each control, the input of the master's group
it scales and how. `NG_ES_Master` (`WW_ES_Master` rows): Intensity and Tint scale `ParticleColor` (the colour every
texture and tint is multiplied by), Opacity scales `ParticleColor A` (the alpha's last factor). A control a master has
no input for is `null` with the reason.

The values live on the block's objects (`ww_art_intensity`, `ww_art_tint`, `ww_art_opacity`, `ww_art_on`), so the
materials stay shared and the controls are keyable per object. A material is wired the first time a control of one of
its blocks leaves its default: the mapped input then reads its own value (link or default) times the control, through
Attribute (Object) nodes switched by `ww_art_on`. An object without `ww_art_on` reads 0 there, so every other user of
the material sees the input exactly as before.
"""

from ..effects import row_engine
from ..core import modifiers, reroute

ON = "ww_art_on"
PROPS = {"Intensity": "ww_art_intensity", "Tint": "ww_art_tint", "Opacity": "ww_art_opacity"}
DEFAULTS = {"Intensity": 1.0, "Tint": (1.0, 1.0, 1.0), "Opacity": 1.0}
TAG = "ww_art_node"                         # on a material node this module added: the input it serves


def artist_map(material):
    """{control: {"input": name, "op": "scale" | "tint"}} of the material's master row, or {}.

    A control given as a plain input name is that input with no `op`, as an entry that leaves `op` out (the material
    wiring picks by the input's type; only a modifier input needs `op` "scale")."""
    row = row_engine.row_of(material.get("ww_master")) if material is not None else {}
    found = {}
    for control, spec in (row.get("artist") or {}).items():
        if isinstance(spec, dict):
            found[control] = spec
        elif isinstance(spec, str) and control in PROPS:
            found[control] = {"input": spec}
    return found


def master_group(material, inputs):
    """The material's group node that has every input of `inputs`, or None."""
    for node in material.node_tree.nodes:
        if node.type == "GROUP" and node.node_tree is not None and all(name in node.inputs for name in inputs):
            return node
    return None


def input_nodes(material, mapping):
    """{input: the material's group node it is on} for every mapped input that has one.

    One node that has every input serves them all (the usual master). Otherwise each input is looked up on its own: the
    group node the row names (`node`, by name or label) if it has the input, else the first node that has it. An input
    no material node has (it sits on a modifier) is left out."""
    inputs = {spec["input"] for spec in mapping.values()}
    whole = master_group(material, inputs)
    if whole is not None:
        return {name: whole for name in inputs}
    groups = [n for n in material.node_tree.nodes if n.type == "GROUP" and n.node_tree is not None]
    found = {}
    for spec in mapping.values():
        name = spec["input"]
        if name in found:
            continue
        has = [n for n in groups if name in n.inputs]
        named = [n for n in has if spec.get("node") in (n.name, n.label)]
        if named or has:
            found[name] = (named or has)[0]
    return found


def wire(material):
    """The material's mapped inputs read their value times the object's controls. Idempotent; the inputs wired.

    Inputs that live on a modifier instead (see `wire_modifiers`) are skipped here."""
    mapping = artist_map(material)
    tree = material.node_tree
    if not mapping or tree is None:
        return []
    nodes_of = input_nodes(material, mapping)
    inputs = set(nodes_of)
    if not inputs:
        return []
    node = nodes_of[sorted(inputs)[0]]
    done = {n.get(TAG) for n in tree.nodes if n.get(TAG)}
    nodes = {}

    def attribute(name):
        if name not in nodes:
            made = tree.nodes.new("ShaderNodeAttribute")
            made.attribute_type, made.attribute_name = "OBJECT", name
            made[TAG] = "attribute"
            made.label = "Block look"
            made.location = (node.location.x - 900, node.location.y - 160 * len(nodes))
            nodes[name] = made
        return nodes[name]

    wired = []
    for name in sorted(inputs):
        if name in done:
            wired.append(name)
            continue
        node = nodes_of[name]
        socket = node.inputs[name]
        controls = [c for c, spec in mapping.items() if spec["input"] == name]
        source = reroute.source(socket)
        colour = hasattr(socket.default_value, "__len__")
        if colour:
            # factor = mix(white, tint x intensity, on); input = own x factor
            scale = tree.nodes.new("ShaderNodeVectorMath")
            scale.operation = "SCALE"
            scale.inputs[0].default_value = (1.0, 1.0, 1.0)
            scale.inputs["Scale"].default_value = 1.0
            if "Tint" in controls:
                tree.links.new(attribute(PROPS["Tint"]).outputs["Color"], scale.inputs[0])
            if "Intensity" in controls:
                tree.links.new(attribute(PROPS["Intensity"]).outputs["Fac"], scale.inputs["Scale"])
            gate = tree.nodes.new("ShaderNodeMix")
            gate.data_type = "RGBA"
            gate.inputs[6].default_value = (1.0, 1.0, 1.0, 1.0)
            tree.links.new(attribute(ON).outputs["Fac"], gate.inputs[0])
            tree.links.new(scale.outputs[0], gate.inputs[7])
            apply = tree.nodes.new("ShaderNodeMix")
            apply.data_type, apply.blend_type = "RGBA", "MULTIPLY"
            apply.inputs[0].default_value = 1.0
            if source is not None:
                tree.links.new(source, apply.inputs[6])
            else:
                apply.inputs[6].default_value = tuple(socket.default_value)[:4]
            tree.links.new(gate.outputs[2], apply.inputs[7])
            tree.links.new(apply.outputs[2], socket)
            made = [scale, gate, apply]
        else:
            # factor = mix(1, control, on); input = own x factor
            gate = tree.nodes.new("ShaderNodeMix")
            gate.data_type = "FLOAT"
            gate.inputs[2].default_value = 1.0
            control = next(iter(controls))
            tree.links.new(attribute(ON).outputs["Fac"], gate.inputs[0])
            tree.links.new(attribute(PROPS[control]).outputs["Fac"], gate.inputs[3])
            apply = tree.nodes.new("ShaderNodeMath")
            apply.operation = "MULTIPLY"
            if source is not None:
                tree.links.new(source, apply.inputs[0])
            else:
                apply.inputs[0].default_value = float(socket.default_value)
            tree.links.new(gate.outputs[0], apply.inputs[1])
            tree.links.new(apply.outputs[0], socket)
            made = [gate, apply]
        for i, item in enumerate(made):
            item[TAG] = name
            item.label = "Block look"
            item.location = (node.location.x - 600 + 180 * i, node.location.y - 200 - 160 * len(wired))
        wired.append(name)
    return wired


def modifier_inputs(material, obj):
    """[(control, modifier, socket identifier)] of the mapped inputs no material node has but one of `obj`'s geometry
    nodes modifiers does (the row's `node` names the modifier; a modifier whose group has the input also serves)."""
    mapping = artist_map(material)
    served = input_nodes(material, mapping)
    found = []
    for control, spec in mapping.items():
        name = spec["input"]
        if name in served or spec.get("op") != "scale":
            continue
        for mod in getattr(obj, "modifiers", ()):
            group = getattr(mod, "node_group", None)
            if mod.type != "NODES" or group is None:
                continue
            ident = next((i.identifier for i in group.interface.items_tree
                          if getattr(i, "item_type", "") == "SOCKET" and i.in_out == "INPUT" and i.name == name), None)
            if ident is not None and spec.get("node") in (None, mod.name):
                found.append((control, mod, ident))
                break
    return found


def wire_modifiers(material, obj):
    """The object's modifier inputs the row maps read their value times the object's control, by a driver.
    Idempotent; the inputs wired. The control reads 1 where `ww_art_on` is 0, so an unset object keeps its value."""
    wired = []
    for control, mod, ident in modifier_inputs(material, obj):
        path = modifiers.input_path(mod, ident)
        if any(fc.data_path == path for fc in (obj.animation_data.drivers if obj.animation_data else ())):
            wired.append(ident)
            continue
        base = float(modifiers.get_input(mod, ident))
        fcurve = obj.driver_add(path)
        driver = fcurve.driver
        driver.type = "SCRIPTED"
        for var, prop in (("on", ON), ("c", PROPS[control])):
            made = driver.variables.new()
            made.name, made.type = var, "SINGLE_PROP"
            made.targets[0].id = obj
            made.targets[0].data_path = '["%s"]' % prop
        driver.expression = "%r * (1.0 + on * (c - 1.0))" % base
        wired.append(ident)
    return wired


def unwire_modifiers(obj):
    """The look drivers out of `obj`'s modifier inputs; each keeps the value its driver gave."""
    data = obj.animation_data
    for fc in [f for f in (data.drivers if data else ()) if f.data_path.startswith("modifiers[")
               and any(v.targets[0].data_path in ('["%s"]' % ON,) for v in f.driver.variables)]:
        obj.driver_remove(fc.data_path)


def apply(objects, values):
    """`values` ({control: value}) on `objects`: their properties set, their materials wired once a value leaves its
    default. Returns (objects reached, materials wired)."""
    reached, trees = 0, set()
    changed = any(_differs(values.get(c, d), d) for c, d in DEFAULTS.items())
    for obj in objects:
        slots = [s.material for s in getattr(obj, "material_slots", []) if s.material is not None]
        mapped = [m for m in slots if artist_map(m)]
        if not mapped:
            continue
        for control, default in DEFAULTS.items():
            value = values.get(control, default)
            obj[PROPS[control]] = list(value) if isinstance(value, (tuple, list)) else float(value)
        if changed or ON in obj:
            obj[ON] = 1.0
        if changed:
            for material in mapped:
                if material.name not in trees and wire(material):
                    trees.add(material.name)
                if wire_modifiers(material, obj):
                    trees.add(material.name)
        obj.update_tag()
        reached += 1
    return reached, len(trees)


def _differs(value, default):
    if isinstance(default, tuple):
        return any(abs(float(a) - float(b)) > 1e-6 for a, b in zip(value, default))
    return abs(float(value) - float(default)) > 1e-6


def unwire(material):
    """The look nodes out of `material`: each input reads what it read before."""
    tree = material.node_tree
    for name in {n.get(TAG) for n in tree.nodes if n.get(TAG) and n.get(TAG) != "attribute"}:
        made = [n for n in tree.nodes if n.get(TAG) == name]
        last = next((n for n in made if n.outputs and any(lk.to_node.get(TAG) != name for o in n.outputs
                                                         for lk in reroute.links_from(o))), None)
        if last is None:
            continue
        own_input = last.inputs[6] if last.bl_idname == "ShaderNodeMix" else last.inputs[0]
        targets = [lk.to_socket for o in last.outputs for lk in reroute.links_from(o)]
        source = reroute.source(own_input)
        for socket in targets:
            if source is not None:
                tree.links.new(source, socket)
            else:
                value = own_input.default_value
                socket.default_value = (tuple(value)[:len(socket.default_value)] if hasattr(value, "__len__")
                                        else value)
    for node in [n for n in tree.nodes if n.get(TAG)]:
        tree.nodes.remove(node)
    reroute.prune(tree)
