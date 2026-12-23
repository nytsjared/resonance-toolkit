"""Nightmare Mode: a monster's Nightmare (ShadowLord) state, on and off.

A tool in Shading Tools that works on the selected monster, not an import choice. No JSON says
which monsters are Nightmare variants (`UseShadowLordMaterialDynamic` is a runtime value, 0 in
every MI), so the user decides. On:

* the body (`NG_Shader_Monster` in every `WW_Monster_*` copy, the part's Buff State copies included):
  `UseNightmare` -- the holographic add and the orange rim, its values the group's own (a controller's rim state
  has its orange rim off, `NightmareRimIntensity` 0, and keeps the holographic add);
* the outlines (the values the game draws Linren's Nightmare outline with): every `GN_Outlines` takes
  `UseOutlineFX` and the runtime GN values, its `WW_Shader_Outline` copy the runtime FX values on
  `NGO`, the Nightmare tiling on `SLUV` and `T_Tile_530002` in `SLTex`.

What each input held is kept before the first write (on the material for its nodes, on the
object for its modifiers) and put back on Off, so turning it off returns the setup's values.
"""

import json

import bpy

from ...importer import finish
from ...core import kinds, modifiers, naming, paths
from .. import outlines, textures
from ...states import state_switch

PROPERTY = "ww_nightmare"               # on the armature: the state shown
SAVED = "ww_nightmare_saved"            # on a material / object: the values before
BODY_GROUP = "NG_Shader_Monster"
BODY = {"UseNightmare": True}
# The game's values for Linren's Nightmare outline, the material side.
OUTLINE_NG = {
    "UseShadowLordMaterialDynamic": 1.0,
    "ShadowLord_ColorMulti": (1.0, 0.71, 0.7, 1.0),
    "E_Rim_Channel": (-1.0, 0.0, 0.0), "E_Rim_Channel_A": 0.0,
    "E_Rim_RimColor": (1.0, 0.468333, 0.45, 1.0),
    "E_Rim_UseRim": 1.0, "E_Rim_RimRange": 10.0, "E_Rim_Intensity": 0.8,
    "E_Rim_UseTex": 1.0,
    "E_Rim_FootMaskBias": -0.95, "E_Rim_FootMaskRange": 6.0, "E_Rim_FootMaskLRCenter": -0.5,
    "E_Rim_FootMaskLRSwitch": -1.0, "E_Rim_UseFootMask": 0.0,
}
OUTLINE_UV = {"ShadowLord_ColorTiling": (5.0, 0.6, 0.0), "ShadowLord_ColorTiling_A": 0.05}
# The same outline's values on the GN side; `UseOutlineFX` is what turns the FX branch on.
OUTLINE_GN = {"UseOutlineFX": True, "UseShadowLordMaterialDynamic": 1.0,
              "E_UV3Dissolve_WarpWPOSize": 0.0}
NIGHTMARE_TILE = "Client/Content/Aki/Effect/Texture/Tile/T_Tile_530002.png"
IMAGE_KEY = "image:" + outlines.SL_TEX


def armature_of(obj):
    """The selected monster's armature, or None when the selection is not a monster."""
    armature = state_switch.armature_of(obj)
    if armature is None:
        return None
    return armature if kinds.kind_of(armature.get(finish.MODEL_PROPERTY)) == kinds.MONSTER \
        else None


def is_on(armature):
    return bool(armature.get(PROPERTY)) if armature is not None else False


def plain(value):
    if hasattr(value, "__len__") and not isinstance(value, str):
        return [float(v) for v in value]
    return value


def part_objects(armature):
    return [o for o in armature.children if o.type == "MESH"]


def part_materials(obj):
    """Every material a part can show: its slot materials, its Buff State copies and the plain one kept while a state
    is shown."""
    from ...states import controllers
    found = [slot.material for slot in obj.material_slots]
    try:
        states = json.loads(obj.get(controllers.STATES_PROPERTY, "{}"))
    except ValueError:
        states = {}
    found += [bpy.data.materials.get(entry.get("material") or "") for entry in states.values()]
    found.append(bpy.data.materials.get(obj.get(controllers.NONE_PROPERTY, "")))
    kept = obj.get(controllers.NONE_MATERIAL)
    found.append(kept if isinstance(kept, bpy.types.Material) else None)
    return found


def body_materials(armature):
    """The monster body materials of every part, whichever one the part shows (a Buff State's copy and the plain
    material wear the mode alike, so it does not depend on which is shown). A rim state's copy has its Nightmare rim
    off (`e_rim`: `NightmareRimIntensity` 0)."""
    found = []
    for obj in part_objects(armature):
        for material in part_materials(obj):
            if (material is not None and material not in found and material.node_tree
                    and any(n.type == "GROUP" and n.node_tree is not None
                            and naming.same(n.node_tree.name, BODY_GROUP)
                            for n in material.node_tree.nodes)):
                found.append(material)
    return found


def outline_targets(armature):
    """[(object, its GN_Outlines modifiers, their outline copies)]."""
    found = []
    for obj in part_objects(armature):
        mods = outlines.outline_modifiers(obj)
        if not mods:
            continue
        copies = []
        for modifier in mods:
            ids = modifiers.input_identifiers(modifier.node_group)
            copy = modifiers.get_input(modifier, ids.get("Outline Material", ""))
            if copy is not None and copy not in copies:
                copies.append(copy)
        found.append((obj, mods, copies))
    return found


# ------------------------------------------------------------------------------ the writes

def write_node(node, values, saved, prefix):
    """Write `values` on a node's unlinked inputs, keeping what each held under `prefix`."""
    written = 0
    if node is None:
        return written
    for name, value in values.items():
        socket = node.inputs.get(name)
        if socket is None or socket.is_linked:
            continue
        saved.setdefault("%s:%s" % (prefix, name), plain(socket.default_value))
        current = socket.default_value
        if hasattr(current, "__len__"):
            socket.default_value = tuple(value)[:len(current)] + tuple(current)[len(value):]
        else:
            socket.default_value = type(current)(value)
        written += 1
    return written


def restore_node(node, saved, prefix):
    if node is None:
        return
    for key, value in saved.items():
        node_prefix, _colon, name = key.partition(":")
        socket = node.inputs.get(name) if node_prefix == prefix else None
        if socket is None or socket.is_linked:
            continue
        socket.default_value = tuple(value) if isinstance(value, list) else value


def load_tile(armature):
    model = state_switch.model_path_of(armature)
    root = paths.find_export_root(model) if model is not None else None
    if root is None:
        return None
    path = paths.to_path(root) / NIGHTMARE_TILE
    if not path.is_file():
        return None
    image = bpy.data.images.load(str(path), check_existing=True)
    textures.set_colorspace(image, "sRGB")
    return image


def get_saved(owner):
    try:
        return json.loads(owner.get(SAVED, "{}"))
    except (TypeError, ValueError):
        return {}


def switch_on(armature, report):
    tile = load_tile(armature)
    if tile is None:
        report.append("T_Tile_530002 is not in the export, so SLTex keeps its image")
    bodies = 0
    for material in body_materials(armature):
        saved = get_saved(material)
        for node in material.node_tree.nodes:
            if node.type == "GROUP" and node.node_tree is not None \
                    and naming.same(node.node_tree.name, BODY_GROUP):
                bodies += bool(write_node(node, BODY, saved, BODY_GROUP))
        material[SAVED] = json.dumps(saved)
    lines = 0
    for obj, mods, copies in outline_targets(armature):
        saved = get_saved(obj)
        for modifier in mods:
            ids = modifiers.input_identifiers(modifier.node_group)
            for name, value in OUTLINE_GN.items():
                if name not in ids:
                    continue
                key = "%s:%s" % (modifier.name, name)
                saved.setdefault(key, plain(modifiers.get_input(modifier, ids[name])))
                modifiers.set_input(modifier, ids[name], value)
            outlines.sync_time(obj)
            obj.update_tag()
            lines += 1
        obj[SAVED] = json.dumps(saved)
        for copy in copies:
            tree = copy.node_tree
            saved = get_saved(copy)
            write_node(tree.nodes.get(outlines.NGO), OUTLINE_NG, saved, outlines.NGO)
            write_node(tree.nodes.get(outlines.SL_UV), OUTLINE_UV, saved, outlines.SL_UV)
            image_node = tree.nodes.get(outlines.SL_TEX)
            if image_node is not None and tile is not None:
                saved.setdefault(IMAGE_KEY, image_node.image.name if image_node.image else "")
                image_node.image = tile
            copy[SAVED] = json.dumps(saved)
    armature[PROPERTY] = True
    return bodies, lines


def switch_off(armature):
    bodies = 0
    for material in body_materials(armature):
        saved = get_saved(material)
        for node in material.node_tree.nodes:
            if node.type == "GROUP" and node.node_tree is not None \
                    and naming.same(node.node_tree.name, BODY_GROUP):
                restore_node(node, saved, BODY_GROUP)
                bodies += 1
        material.pop(SAVED, None)
    lines = 0
    for obj, mods, copies in outline_targets(armature):
        saved = get_saved(obj)
        for modifier in mods:
            ids = modifiers.input_identifiers(modifier.node_group)
            for name in OUTLINE_GN:
                key = "%s:%s" % (modifier.name, name)
                if key in saved and name in ids:
                    value = saved[key]
                    modifiers.set_input(modifier, ids[name],
                                        tuple(value) if isinstance(value, list) else value)
            outlines.sync_time(obj)
            obj.update_tag()
            lines += 1
        obj.pop(SAVED, None)
        for copy in copies:
            tree = copy.node_tree
            saved = get_saved(copy)
            restore_node(tree.nodes.get(outlines.NGO), saved, outlines.NGO)
            restore_node(tree.nodes.get(outlines.SL_UV), saved, outlines.SL_UV)
            image_node = tree.nodes.get(outlines.SL_TEX)
            if image_node is not None and IMAGE_KEY in saved:
                image_node.image = bpy.data.images.get(saved[IMAGE_KEY]) if saved[IMAGE_KEY] \
                    else None
            copy.pop(SAVED, None)
    armature[PROPERTY] = False
    return bodies, lines


def toggle(armature):
    """Flip the monster's Nightmare state. Returns (now on, bodies, outlines, problems)."""
    from .. import env_lights
    problems = []
    if is_on(armature):
        bodies, lines = switch_off(armature)
        env_lights.reapply(armature)
        return False, bodies, lines, problems
    bodies, lines = switch_on(armature, problems)
    env_lights.reapply(armature)
    return True, bodies, lines, problems


class WW_OT_nightmare_mode(bpy.types.Operator):
    """Switches echo into a Nightmare state"""

    bl_idname = "ww.nightmare_mode"
    bl_label = "Nightmare Mode"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        from .. import hologram
        armature = armature_of(context.active_object)
        if armature is None:
            cls.poll_message_set("Select a monster set up by Run Setup")
            return False
        if hologram.is_on(armature) and not is_on(armature):
            cls.poll_message_set("Hologram is on: the two exclude each other")
            return False
        return True

    def execute(self, context):
        armature = armature_of(context.active_object)
        if armature is None:
            self.report({"ERROR"}, "Select a monster set up by Run Setup")
            return {"CANCELLED"}
        on, bodies, lines, problems = toggle(armature)
        from ...states import state_list
        armature[state_list.LABEL_PROPERTY] = state_list.shown_label(armature)
        for problem in problems:
            self.report({"WARNING"}, problem)
        self.report({"INFO"}, "Nightmare Mode %s: %d body material(s), %d outline(s)"
                              % ("on" if on else "off", bodies, lines))
        return {"FINISHED"}


CLASSES = (WW_OT_nightmare_mode,)
