"""Hologram: the Luosela hologram on any model, a mode of the State list (beside Nightmare, which it excludes).

**On**, for one armature (a refusal of the whole changes nothing):

1. refused while Nightmare is on, without the compendium, or when its recipe fails the check (`hologram_recipe`);
2. the ten hologram groups appended once, reused after;
3. the controller's values (`hologram_controller`): the model's own, the one picked, or Luosela's TouYing;
4. per material of the model's meshes (slots and every `GN_Outlines` outline material, the shader's templates left
   out), its role from its main group; a material is refused with its reason, unchanged, when it is not one the
   wiring knows: hologram nodes not made by the mode, a linked `IsFace` / `IsHair`, not exactly one `NG_Translucency`
   and `NG_AOVs`, a group without its `RT3 Hook`;
5. the frame built once from the recipe and given the controller's values, the mask image and the view values; a
   material that was on before keeps its parked frame and gets its switches back;
6. wired per role, every link and value it overwrites recorded on the material first; `Holo USE` on and the render
   method Dithered;
7. on every mesh that shows such a material: the outline's FX on, its half-width law on, its flatten factor 0.1
   (recorded), and `GN_HologramJitter` last in the stack;
8. `ww_hologram` on the armature.

**Off** puts every recorded link and value back on the same nodes, the render method too, parks the frame (its
switches off, kept on the material) and the objects' inputs back, the jitter off and hidden. Nothing is deleted, so a
second On is quick and the same. A material shared with another armature in the mode stays on.

**View values**: `ViewSizeX` / `ViewSizeY` (whole pixels) and `HalfFOV` (from the sensor fit) on every material's
hologram apply and clip nodes, parked ones included, never the clip inside the apply group: the dither is locked to
the screen pixel. Update Scene and a change of the render size set them (`refresh_view`), and Nightmare: Red's mask
UV size with them.
"""

import json
import re
from pathlib import Path

import bpy

from ..core import naming
from . import hologram_controller, hologram_recipe
from ..core import reroute

PROPERTY = "ww_hologram"                    # on the armature: the mode is on
CONTROLLER = "ww_hologram_controller"       # on the armature: the controller the mode was put on with
SAVED = "ww_hologram_saved"                 # on a material or object: what the mode overwrote, while on
PARKED = "ww_hologram_parked"               # on a material: its frame's switches, while off
TEMPLATES = {"WW_Shader_Character_V1", "WW_Shader_Character_V2", "WW_Shader_Eye", "WW_Shader_Outline",
             "WW_Shader_Monster", "WW_Shader_MonsterPBR", "WW_NewShader_V2Body", "WW_NewShader_V2Face", "WW_Glass",
             "WW_XingStar"}
MAIN_GROUPS = {"NG_Outline": "outline", "NG_Shader_Eye": "eye", "NG_Shader_Character_V2": "v2",
               "NG_Shader_Character_V1": "v1", "NG_Shader_Monster": "monster", "NG_Shader_MonsterPBR": "monster_pbr"}
ROLE_NODES = {
    "toon_body": ("Holo USE", "Holo Time", "Holo TC", "Holo E UV", "Holo E Off", "Holo E Tex", "Holo Apply",
                  "Holo RT3 In", "Holo RT3", "Holo RT3 Out"),
    "toon_geo": ("Holo USE", "Holo Time", "Holo TC", "Holo E UV", "Holo E Off", "Holo E Tex", "Holo Geo", "Holo Apply",
                 "Holo RT3 In", "Holo RT3", "Holo RT3 Out"),
    "eye": ("Holo USE", "Holo Time", "Holo TC", "Holo E UV", "Holo E Off", "Holo E Tex", "Holo Geo", "Holo Apply",
            "Holo RT3 In", "Holo RT3", "Holo RT3 Out", "Holo Transp", "Holo Cut Mix"),
    "monster_pbr": ("Holo USE", "Holo Time", "Holo TC", "Holo E UV", "Holo E Off", "Holo E Tex", "Holo Apply",
                    "Holo RT3", "Holo RT3 Clamp", "Holo Transp", "Holo Cut Mix"),
    "outline": ("Holo OL TC", "Holo OL UV", "Holo OL Off", "Holo OL Tex", "Holo Clip"),
}
# The outline's look when the controller says nothing about it: Luosela's.
LUOSELA_OUTLINE = {"E_Rim_Channel": (0.0, 1.0, 0.0), "E_Rim_Channel_A": 0.0, "E_Rim_RimColor": (0.297666, 0.360174, 1.0),
                   "E_Rim_UseTex": 1.0, "E_Rim_UseRim": 1.0, "E_Rim_RimRange": 0.1, "E_Rim_Intensity": 0.1,
                   "E_Outline_EmissionColor": (1.40474, 1.915875, 5.0), "E_Outline_UseTex": 0.0}
OBJECT_INPUTS = (("UseOutlineFX", True), ("UseHalfWidthLaw", True), ("FlattenFactor", 0.1))
JITTER = "GN_HologramJitter"
NO_BURST = -1000000.0                       # Trigger Time far in the past: the burst never plays
FACE_SHADOW_COLLECTION = "WW_FaceShadowMesh"


def socket(node, key, output=False):
    return hologram_recipe.socket(node, key, output)


# ---------------------------------------------------------------------- the model

def is_on(armature):
    return bool(armature is not None and armature.get(PROPERTY))


def available(armature):
    """Any imported model can be shown as a hologram."""
    from ..importer import finish
    return armature is not None and armature.type == "ARMATURE" and finish.MODEL_PROPERTY in armature


def model_and_root(armature):
    from ..core import prefs
    from ..importer import finish
    model = finish.model_of(armature)
    model = str(model) if model else None
    return model, (prefs.export_root(Path(model)) if model else None)


def controllers(armature):
    """The model's own hologram controllers (the first is the default); [] when it takes Luosela's."""
    model, root = model_and_root(armature)
    return hologram_controller.controllers(root, model) if model and root else []


def part_objects(armature):
    return [o for o in armature.children if o.type == "MESH"
            and not any(c.name == FACE_SHADOW_COLLECTION for c in o.users_collection)]


def outline_material(modifier):
    from ..core import modifiers
    group = modifier.node_group
    item = next((i for i in group.interface.items_tree if i.item_type != "PANEL" and i.in_out == "INPUT"
                 and i.name == "Outline Material"), None) if group else None
    return modifiers.get_input(modifier, item.identifier) if item is not None else None


def targets(armature):
    """(objects, {material name: material}, {object name: [material names]}): slot and outline materials."""
    objects = part_objects(armature)
    found, of_object = {}, {}
    for obj in objects:
        names = []
        for slot in obj.material_slots:
            if slot.material is not None and slot.material.node_tree is not None:
                names.append(slot.material.name)
                found[slot.material.name] = slot.material
        for modifier in obj.modifiers:
            if modifier.type == "NODES" and modifier.node_group \
                    and naming.strip_suffix(modifier.node_group.name) == "GN_Outlines":
                material = outline_material(modifier)
                if isinstance(material, bpy.types.Material) and material.node_tree is not None:
                    names.append(material.name)
                    found[material.name] = material
        of_object[obj.name] = names
    for name in [n for n in found if naming.strip_suffix(n) in TEMPLATES]:
        del found[name]
    return objects, found, of_object


def groups_of(material):
    found = {}
    for node in material.node_tree.nodes:
        if node.bl_idname == "ShaderNodeGroup" and node.node_tree is not None:
            found.setdefault(naming.strip_suffix(node.node_tree.name), []).append(node)
    return found


def role_of(material):
    """(role, main group node), or (None, why)."""
    if material is None or material.node_tree is None:
        return None, "no node tree"
    mains = [(MAIN_GROUPS[name], nodes) for name, nodes in groups_of(material).items() if name in MAIN_GROUPS]
    if not mains:
        return None, "no main group (not a character, monster or outline material)"
    if sum(len(nodes) for _r, nodes in mains) != 1:
        return None, "%d main groups (one wanted)" % sum(len(nodes) for _r, nodes in mains)
    return mains[0][0], mains[0][1][0]


def slot_name(material, role):
    """The slot a material stands for, as a controller's filter names slots: `MI_Face`, `OL_Face`."""
    match = re.match(r"^WW_[A-Za-z]*Shader_(?:Outline_)?([A-Za-z0-9]+)", material.name)
    part = match.group(1) if match else material.name
    return ("OL_" if role == "outline" else "MI_") + part


def holo_nodes(material):
    return [n for n in material.node_tree.nodes if n.name.startswith("Holo ")]


def foreign(material):
    """Why hologram nodes in the material are not the mode's own, or None."""
    tree = material.node_tree
    nodes = holo_nodes(material)
    if not nodes:
        return None
    frames = {n.name for n in tree.nodes if n.bl_idname == "NodeFrame" and n.label in hologram_recipe.FRAMES}
    if SAVED not in material:
        for link in reroute.links(tree):
            if link.from_node.name.startswith("Holo ") and not link.to_node.name.startswith("Holo "):
                return "hologram nodes wired in by hand (no record of what they replaced)"
    for node in nodes:
        if node.bl_idname != "NodeFrame" and (node.parent is None or node.parent.name not in frames):
            return "node %s is not in a frame labelled Hologram" % node.name
    return None


# ---------------------------------------------------------------------- recording what is overwritten

def source_of(sock):
    """(node, output) feeding an input, through reroutes; None when unlinked."""
    if not sock.is_linked:
        return None
    link = sock.links[0]
    node, out = link.from_node, link.from_socket
    for _ in range(60):
        if node.bl_idname != "NodeReroute":
            break
        if not node.inputs[0].is_linked:
            return None
        link = node.inputs[0].links[0]
        node, out = link.from_node, link.from_socket
    return node, out


class Wire:
    """Links and values written into a material, each overwritten input recorded first:
    {"<node>:<input identifier>": {"link": [from node, from output]} | {"value": v} | {"unlinked": true}}."""

    def __init__(self, tree, saved):
        self.tree, self.saved = tree, saved

    def record(self, sock):
        key = "%s:%s" % (sock.node.name, sock.identifier)
        if key in self.saved:
            return
        if reroute.source(sock) is not None:
            found = reroute.source(sock)
            self.saved[key] = {"link": [found.node.name, found.identifier]}
        elif hasattr(sock, "default_value"):
            self.saved[key] = {"value": hologram_recipe.plain(sock.default_value)}
        else:
            self.saved[key] = {"unlinked": True}

    def link(self, into, out):
        self.record(into)
        reroute.unlink(self.tree, into)
        self.tree.links.new(out, into)

    def value(self, sock, value):
        self.record(sock)
        reroute.unlink(self.tree, sock)
        hologram_recipe.set_socket(sock, value)


def restore(tree, saved):
    for key, record in saved.items():
        if ":" not in key:
            continue
        node_name, identifier = key.rsplit(":", 1)
        node = tree.nodes.get(node_name)
        sock = next((s for s in node.inputs if s.identifier == identifier), None) if node else None
        if sock is None:
            continue
        reroute.unlink(tree, sock)
        if "link" in record:
            source = tree.nodes.get(record["link"][0])
            out = next((s for s in source.outputs if s.identifier == record["link"][1]), None) if source else None
            if out is not None:
                tree.links.new(out, sock)
        elif "value" in record and hasattr(sock, "default_value"):
            hologram_recipe.set_socket(sock, record["value"])


# ---------------------------------------------------------------------- one material

def emissions_after(output):
    """The Emission nodes `output` reaches. The eye's colour can pass through effect groups (Second, Rim) on its way
    to the Emission, so the hologram goes in just before the Emission, after those effects, as on the body."""
    found, seen, todo = [], set(), [output]
    while todo:
        sock = todo.pop()
        for link in sock.links:
            node = link.to_node
            if node.name in seen:
                continue
            seen.add(node.name)
            if node.bl_idname == "ShaderNodeEmission":
                found.append(node)
            else:
                todo.extend(node.outputs)
    return found


def plan(material, role, main):
    """What the material's wiring needs, checked; ValueError(why) when it cannot be wired. Changes nothing."""
    tree = material.node_tree
    found = groups_of(material)
    planned = {"role": role, "main": main}
    if role == "outline":
        for key in ("E_Tex_Color", "E_Tex_Color_A", "Clip Keep"):
            if socket(main, key).is_linked:
                raise ValueError("NG_Outline's %s is linked" % key)
        planned.update(nodes=ROLE_NODES["outline"], frame="Hologram Outline")
        return planned
    if role in ("v2", "v1", "monster"):
        if not any(s.name == "RT3 Hook" for s in main.inputs):
            raise ValueError("%s has no RT3 Hook" % naming.strip_suffix(main.node_tree.name))
        translucency, aovs = found.get("NG_Translucency", []), found.get("NG_AOVs", [])
        if len(translucency) != 1 or len(aovs) != 1:
            raise ValueError("%d NG_Translucency and %d NG_AOVs (one each wanted)" % (len(translucency), len(aovs)))
        geometry = False
        if role != "monster":
            for key in ("IsFace", "IsHair"):
                sock = main.inputs.get(key)
                if sock is not None:
                    if sock.is_linked:
                        raise ValueError("%s is linked, so the part cannot be told" % key)
                    geometry = geometry or bool(sock.default_value)
        planned.update(tr=translucency[0], aov=aovs[0], geo=geometry, frame="Hologram",
                       nodes=ROLE_NODES["toon_geo" if geometry else "toon_body"])
        if source_of(planned["tr"].inputs["Color"]) is None or source_of(planned["tr"].inputs["Opacity Mask"]) is None \
                or source_of(planned["aov"].inputs["RimColor"]) is None:
            raise ValueError("NG_Translucency's Color or Opacity Mask, or NG_AOVs' RimColor, is unlinked")
        return planned
    outputs = [n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial" and n.is_active_output]
    if role == "eye":
        if not any(s.name == "RT3 Hook" for s in main.inputs):
            raise ValueError("NG_Shader_Eye has no RT3 Hook")
        emissions = emissions_after(socket(main, "Final", output=True))
        if len(emissions) != 1 or len(outputs) != 1 or source_of(outputs[0].inputs["Surface"]) is None \
                or source_of(emissions[0].inputs["Color"]) is None:
            raise ValueError("the eye needs one Emission after Final and one active Material Output with a surface")
        planned.update(emi=emissions[0], out=outputs[0], nodes=ROLE_NODES["eye"], frame="Hologram")
        return planned
    if role == "monster_pbr":
        bsdfs = [n for n in tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"]
        aovs = found.get("NG_AOVs", [])
        if len(bsdfs) != 1 or len(outputs) != 1 or len(aovs) != 1:
            raise ValueError("a PBR monster needs one Principled BSDF, one active Material Output and one NG_AOVs")
        base = source_of(bsdfs[0].inputs["Base Color"])
        surface = source_of(outputs[0].inputs["Surface"])
        if base is None or base[0] != main or surface is None or surface[0] != bsdfs[0]:
            raise ValueError("the Principled BSDF is not between NG_Shader_MonsterPBR and the Material Output")
        planned.update(bsdf=bsdfs[0], out=outputs[0], aov=aovs[0], nodes=ROLE_NODES["monster_pbr"], frame="Hologram")
        return planned
    raise ValueError("role %s" % role)


def wire(material, planned, made, wiring):
    """The frame's nodes into the material for its role (the mode's own inputs are not recorded)."""
    tree = material.node_tree
    role, main = planned["role"], planned["main"]
    if role == "outline":
        texture, clip = made["Holo OL Tex"], made["Holo Clip"]
        wiring.link(socket(main, "E_Tex_Color"), texture.outputs["Color"])
        wiring.link(socket(main, "E_Tex_Color_A"), texture.outputs["Alpha"])
        wiring.link(socket(main, "Clip Keep"), socket(clip, "Keep", output=True))
        return
    apply = made["Holo Apply"]
    if role in ("v2", "v1", "monster"):
        translucency, aov = planned["tr"], planned["aov"]
        tree.links.new(source_of(translucency.inputs["Color"])[1], socket(apply, "Final"))
        tree.links.new(source_of(translucency.inputs["Opacity Mask"])[1], socket(apply, "Opacity"))
        tree.links.new(source_of(aov.inputs["RimColor"])[1], socket(apply, "RimColor"))
        translucent = translucency.inputs["UseTranslucent"]
        if translucent.is_linked:
            tree.links.new(source_of(translucent)[1], socket(apply, "UseTranslucent"))
        else:
            socket(apply, "UseTranslucent").default_value = bool(translucent.default_value)
        if not planned["geo"]:
            reroute.unlink(tree, socket(apply, "Rim Normal"))
            tree.links.new(socket(main, "Normal", output=True), socket(apply, "Rim Normal"))
        wiring.link(translucency.inputs["Color"], socket(apply, "Final", output=True))
        wiring.link(translucency.inputs["Opacity Mask"], socket(apply, "Opacity", output=True))
        wiring.link(translucency.inputs["UseTranslucent"], socket(apply, "UseTranslucent", output=True))
        wiring.link(aov.inputs["RimColor"], socket(apply, "RimColor", output=True))
        wiring.link(socket(main, "USE Hologram"), made["Holo USE"].outputs[0])
        wiring.link(socket(main, "RT3 Hook"), socket(made["Holo RT3 Out"], "Closure", output=True))
        return
    if role == "eye":
        emission, out = planned["emi"], planned["out"]
        tree.links.new(source_of(emission.inputs["Color"])[1], socket(apply, "Final"))
        wiring.link(emission.inputs["Color"], socket(apply, "Final", output=True))
        tree.links.new(source_of(out.inputs["Surface"])[1], socket(made["Holo Cut Mix"], "Shader_001"))
        wiring.link(out.inputs["Surface"], socket(made["Holo Cut Mix"], "Shader", output=True))
        wiring.link(socket(main, "USE Hologram"), made["Holo USE"].outputs[0])
        wiring.link(socket(main, "RT3 Hook"), socket(made["Holo RT3 Out"], "Closure", output=True))
        return
    bsdf, out, aov = planned["bsdf"], planned["out"], planned["aov"]
    tree.links.new(source_of(bsdf.inputs["Base Color"])[1], socket(made["Holo RT3"], "Composite"))
    tree.links.new(socket(made["Holo RT3"], "Composite", output=True), socket(made["Holo RT3 Clamp"], "A_Color"))
    wiring.link(bsdf.inputs["Base Color"], socket(made["Holo RT3 Clamp"], "Result_Color", output=True))
    emission = source_of(bsdf.inputs["Emission Color"])
    if emission is not None:
        tree.links.new(emission[1], socket(apply, "Final"))
    else:
        hologram_recipe.set_socket(socket(apply, "Final"), bsdf.inputs["Emission Color"].default_value)
    wiring.link(bsdf.inputs["Emission Color"], socket(apply, "Final", output=True))
    tree.links.new(source_of(aov.inputs["RimColor"])[1], socket(apply, "RimColor"))
    wiring.link(aov.inputs["RimColor"], socket(apply, "RimColor", output=True))
    normal = source_of(bsdf.inputs["Normal"])
    if normal is not None:
        tree.links.new(normal[1], socket(apply, "Rim Normal"))
    tree.links.new(bsdf.outputs["BSDF"], socket(made["Holo Cut Mix"], "Shader_001"))
    wiring.link(out.inputs["Surface"], socket(made["Holo Cut Mix"], "Shader", output=True))


def apply_values(made, values):
    """The controller's values onto the built nodes, and the mask's tiling and offset."""
    for target, by_socket in values["values"].items():
        node = made.get(target)
        if node is None or node.bl_idname != "ShaderNodeGroup":
            continue
        for key, value in by_socket.items():
            try:
                sock = socket(node, key)
            except KeyError:
                continue
            if not sock.is_linked and hasattr(sock, "default_value"):
                hologram_recipe.set_socket(sock, value)
    for name, key in (("Holo E UV", "scale"), ("Holo OL UV", "scale"), ("Holo E Off", "offset"),
                      ("Holo OL Off", "offset")):
        if name in made and values.get(key) is not None:
            hologram_recipe.set_socket(made[name].inputs[1], values[key])


def park(material, on):
    """The frame's switches: off and kept on the material (Off), or back (On)."""
    tree = material.node_tree
    switches = [("Holo USE", None)] if "Holo USE" in tree.nodes else []
    for name in ("Holo Apply", "Holo Clip"):
        if name in tree.nodes:
            switches += [(name, "E_Dither_UseDither"), (name, "UseFlatCharacterClip")]
    if on:
        kept = json.loads(material.get(PARKED, "{}"))
        for name, key in switches:
            if key is None:
                tree.nodes[name].outputs[0].default_value = float(kept.get(name, 1.0))
            elif kept.get("%s:%s" % (name, key)) is not None:
                tree.nodes[name].inputs[key].default_value = bool(kept["%s:%s" % (name, key)])
            elif key == "E_Dither_UseDither":
                tree.nodes[name].inputs[key].default_value = True
        material.pop(PARKED, None)
        return
    kept = {}
    for name, key in switches:
        if key is None:
            kept[name] = float(tree.nodes[name].outputs[0].default_value)
            tree.nodes[name].outputs[0].default_value = 0.0
        else:
            kept["%s:%s" % (name, key)] = bool(tree.nodes[name].inputs[key].default_value)
            tree.nodes[name].inputs[key].default_value = False
    material[PARKED] = json.dumps(kept)


# ---------------------------------------------------------------------- objects

def inputs_of(modifier):
    return {i.name: i.identifier for i in modifier.node_group.interface.items_tree
            if i.item_type != "PANEL" and i.in_out == "INPUT"}


def set_input(obj, modifier, name, value):
    from ..core import modifiers
    modifiers.set_input(modifier, inputs_of(modifier)[name], value)
    obj.update_tag()


def get_input(modifier, name):
    from ..core import modifiers
    return modifiers.get_input(modifier, inputs_of(modifier)[name])


def object_on(obj, values, jitter_group, notes):
    saved = {}
    for modifier in obj.modifiers:
        if modifier.type == "NODES" and modifier.node_group \
                and naming.strip_suffix(modifier.node_group.name) == "GN_Outlines":
            names = inputs_of(modifier)
            for name, value in OBJECT_INPUTS:
                if name not in names:
                    notes.append("%s: GN_Outlines has no %s" % (obj.name, name))
                    continue
                saved["%s:%s" % (modifier.name, names[name])] = hologram_recipe.plain(get_input(modifier, name))
                set_input(obj, modifier, name, value)
    if SAVED not in obj:
        obj[SAVED] = json.dumps(saved)
    jitter = next((m for m in obj.modifiers if m.type == "NODES" and m.node_group == jitter_group), None)
    if jitter is None:
        jitter = obj.modifiers.new("HologramJitter", "NODES")
        jitter.node_group = jitter_group
        set_input(obj, jitter, "USE Hologram", True)
        set_input(obj, jitter, "Trigger Time", NO_BURST)
        for key, value in values["values"]["GN_HologramJitter"].items():
            if key in inputs_of(jitter):
                set_input(obj, jitter, key, value)
    else:
        if obj.modifiers[-1] != jitter:
            obj.modifiers.move(list(obj.modifiers).index(jitter), len(obj.modifiers) - 1)
        set_input(obj, jitter, "USE Hologram", True)
        for key, value in values["values"]["GN_HologramJitter"].items():
            if key in inputs_of(jitter):
                set_input(obj, jitter, key, value)          # the shown controller's jitter, not the last one's
        jitter.show_viewport = jitter.show_render = True
    uv = get_input(jitter, "UV0 Attr") if "UV0 Attr" in inputs_of(jitter) else "UV0"
    if uv and uv not in [layer.name for layer in obj.data.uv_layers]:
        notes.append("%s has no UV map %r, so the jitter shows no spikes" % (obj.name, uv))


def object_off(obj):
    if SAVED in obj:
        saved = json.loads(obj[SAVED])
        for modifier in obj.modifiers:
            if modifier.type == "NODES" and modifier.node_group \
                    and naming.strip_suffix(modifier.node_group.name) == "GN_Outlines":
                by_identifier = {v: k for k, v in inputs_of(modifier).items()}
                for key, value in saved.items():
                    name, identifier = key.rsplit(":", 1)
                    if name == modifier.name and identifier in by_identifier:
                        set_input(obj, modifier, by_identifier[identifier], value)
        del obj[SAVED]
    for modifier in obj.modifiers:
        if modifier.type == "NODES" and modifier.node_group \
                and naming.strip_suffix(modifier.node_group.name) == JITTER:
            set_input(obj, modifier, "USE Hologram", False)
            modifier.show_viewport = modifier.show_render = False


# ---------------------------------------------------------------------- view values

def view_values(scene):
    from ..core import camera_view
    width, height = camera_view.pixels(scene)
    found = {"ViewSizeX": float(width), "ViewSizeY": float(height)}
    fov = camera_view.half_fov(scene)
    if fov is not None:
        found["HalfFOV"] = fov
    return found


# The groups whose view inputs follow the render: the hologram's apply and clip, and Nightmare: Red's mask UV.
VIEW_GROUPS = ("NG_HologramApply", "NG_HologramClip", "NG_HologramV1MaskUV")


def refresh_view(scene):
    """Every material's hologram apply and clip nodes (parked ones too) and Nightmare: Red's mask UV at the render's
    size, the apply nodes at the camera's half angle too. Returns (nodes written, (width, height))."""
    values = view_values(scene)
    written = 0
    for material in bpy.data.materials:
        if material.node_tree is None or material.library is not None:
            continue
        for node in material.node_tree.nodes:
            if node.bl_idname != "ShaderNodeGroup" or node.node_tree is None:
                continue
            group = naming.strip_suffix(node.node_tree.name)
            if group not in VIEW_GROUPS:
                continue
            keys = ("ViewSizeX", "ViewSizeY") + (("HalfFOV",) if group == "NG_HologramApply" else ())
            wrote = False
            for key in keys:
                sock = node.inputs.get(key)
                if key in values and sock is not None and not sock.is_linked:
                    sock.default_value = values[key]
                    wrote = True
            written += wrote
    return written, (int(values["ViewSizeX"]), int(values["ViewSizeY"]))


# ---------------------------------------------------------------------- on and off

def compendium():
    from ..core import prefs
    from . import effect_compendium
    return prefs.compendium_blend() or effect_compendium.compendium_path(prefs.shader_blend())


def mask_image(path, recipe_path, notes):
    """The controller's mask, else the recipe's image file; sRGB (the game samples it so), its alpha as data."""
    for candidate in (path, recipe_path):
        if candidate and Path(candidate).is_file():
            image = bpy.data.images.load(candidate, check_existing=True)
            image.colorspace_settings.name = "sRGB"
            image.alpha_mode = "CHANNEL_PACKED"
            if candidate != path and path:
                notes.append("the mask %s is not in the export; the recipe's image %s is used"
                             % (Path(path).name, Path(candidate).name))
            return image
    notes.append("no mask image (controller %s, recipe %s), so the image stays empty" % (path, recipe_path))
    return None


def mode_on(armature, lines, controller=None, scene=None):
    """Hologram on (module docstring). Returns True when it is on; `lines` gets what was refused or not built."""
    from .monster import nightmare
    scene = scene or bpy.context.scene
    if nightmare.is_on(armature):
        lines.append("Hologram not built: Nightmare is on (they exclude each other)")
        return False
    if is_on(armature):
        return True
    path = compendium()
    if path is None:
        lines.append("Hologram not built: no effect compendium chosen")
        return False
    recipe = hologram_recipe.read(path)
    errors = hologram_recipe.check(recipe)
    if errors:
        lines.append("Hologram not built: the compendium's hologram frames are not as expected (%s)"
                     % "; ".join(errors[:3]))
        return False
    groups, absent = hologram_recipe.groups(path)
    if absent:
        lines.append("Hologram not built: the compendium has no %s" % ", ".join(absent))
        return False
    model, root = model_and_root(armature)
    own = controllers(armature)
    chosen = controller if controller else (own[0] if own else None)
    if chosen is None:
        if root is None:
            lines.append("Hologram not built: the model's export is not found")
            return False
        chosen = hologram_controller.fallback(root)
        lines.append("Hologram: %s has no hologram controller of its own; Luosela's TouYing values used"
                     % Path(str(model)).stem)
    values = hologram_controller.load(chosen, root)
    lines += values["notes"]
    if values["unmatched"]:
        lines.append("Hologram: controller names with no socket, not written: %s" % ", ".join(values["unmatched"]))
    objects, materials, of_object = targets(armature)
    props = hologram_controller.slot_filter(chosen)
    from ..states import controller_index
    slots = [slot_name(m, role_of(m)[0] or "") for m in materials.values()]
    allowed, why = controller_index.target_slots(props, slots) if props else (slots, None)
    if why:
        lines.append("Hologram: %s" % why)
    image = mask_image(values["image"], (recipe.get("image") or {}).get("filepath"), lines)
    view = view_values(scene)
    on = {}
    for name, material in materials.items():
        role, main = role_of(material)
        if role is None:
            continue
        if slot_name(material, role) not in allowed:
            continue
        reason = foreign(material)
        if reason:
            lines.append("Hologram not built on %s: %s" % (name, reason))
            continue
        if SAVED in material:
            on[name] = material             # shared with another armature in the mode
            continue
        try:
            planned = plan(material, role, main)
            parked = bool(holo_nodes(material))
            missing = [n for n in planned["nodes"] if parked and n not in material.node_tree.nodes]
            if missing:
                raise ValueError("its parked hologram frame lacks %s" % ", ".join(missing))
        except ValueError as error:
            lines.append("Hologram not built on %s: %s" % (name, error))
            continue
        tree = material.node_tree
        saved = {"render_method": material.surface_render_method, "role": role}
        if parked:
            made = {n: tree.nodes[n] for n in planned["nodes"]}
            park(material, True)
        else:
            made = hologram_recipe.build(material, planned["frame"], planned["nodes"], recipe, planned["main"], groups)
        # A parked frame may hold another controller's look: this controller's mask and values go on either way.
        made["Holo OL Tex" if role == "outline" else "Holo E Tex"].image = image
        apply_values(made, values)
        for target in ("Holo Apply", "Holo Clip"):
            for key, value in view.items():
                sock = made[target].inputs.get(key) if target in made else None
                if sock is not None and not sock.is_linked:
                    sock.default_value = value
        wiring = Wire(tree, saved)
        if role == "outline":
            for key, value in dict(LUOSELA_OUTLINE, **values["values"]["NG_Outline"]).items():
                sock = planned["main"].inputs.get(key)
                if sock is not None and not sock.is_linked:
                    wiring.value(sock, value)
        wire(material, planned, made, wiring)
        if role != "outline":
            made["Holo USE"].outputs[0].default_value = 1.0
        material.surface_render_method = "DITHERED"
        material[SAVED] = json.dumps(saved)
        on[name] = material
    notes = []
    for obj in objects:
        if any(n in on for n in of_object.get(obj.name, [])):
            object_on(obj, values, groups[JITTER], notes)
    lines += notes
    armature[PROPERTY] = True
    armature[CONTROLLER] = Path(chosen).stem
    return True


def shared_with_other(armature, name):
    return any(o.type == "ARMATURE" and o != armature and is_on(o) and name in targets(o)[1] for o in bpy.data.objects)


def mode_off(armature, lines):
    """Hologram off (module docstring). Returns True when it is off."""
    if not is_on(armature):
        return True
    objects, materials, of_object = targets(armature)
    for name, material in materials.items():
        if SAVED not in material:
            continue
        if shared_with_other(armature, name):
            lines.append("Hologram stays on %s: another model in the mode shares it" % name)
            continue
        saved = json.loads(material[SAVED])
        restore(material.node_tree, saved)
        material.surface_render_method = saved.get("render_method", material.surface_render_method)
        park(material, False)
        del material[SAVED]
    for obj in objects:
        has_jitter = any(m.type == "NODES" and m.node_group and naming.strip_suffix(m.node_group.name) == JITTER
                         for m in obj.modifiers)
        if (SAVED in obj or has_jitter) and not any(n in materials and SAVED in materials[n]
                                                    for n in of_object.get(obj.name, [])):
            object_off(obj)
    armature[PROPERTY] = False
    armature.pop(CONTROLLER, None)
    return True
