"""Controller State -- the game's material-controller groups as states to pick.

A `PD_CharacterControllerDataGroup_C` in the character's `DA_Character/<Char>` folder plays its member controllers
together: Jingran's `DA_Fx_Group_N_01` is `DA_Fx_jingran_N_Bangs_01` (ReplaceBaseMaterials: `Bangs02`, `Hair02`,
`Face02`, `Eye02` ...) and `DA_Fx_jingran_N_Maozi_01` (the hood's dissolve). A static import shows one group at a
time, at its **Loop** phase (there is no time line), from what the addon already builds:

* `ReplaceBaseMaterials` -- each replacement onto the part it replaces (the same base part, `Bangs02` onto `Bangs`,
  `split_state`), through State Switch's `apply_moves` (the JSON re-read, textures and values, the outline).
* `bUseDissolve` on parts that carry the fire dissolve (`fire_dissolve`): `GN_SharedValues` `UseDissolve` on and
  `Dissolve Progress` = the loop progress (the `e_diss` / `e_usediss` both the body and the outline read), and on
  `NG_FireDissolve` (body and outline) `DissolveSmooth` -> `E_Dissolve_Smooth`, `DissolveColor` ->
  `E_Dissolve_Emission`, `DissolveChannel` -> `E_Dissolve_Channel RGB` / `A`, the texture sample (`MaskTexture` ->
  `E_Tex`, `TextureScaleAndOffset` -> `E_Tex_ScaleAndOffset XY` / `ZW`, `TextureSpeed` -> `E_Tex_Speed`) and the custom
  parameters by name. A value with no input is reported. The values before are kept and come back with **None**.
* `ReplaceMaterial` and custom parameters -- the state materials the import built for the controller
  (`controllers.py`), shown through Buff State (`buff_states.apply`); one the import did not build is reported.
* A monster's or Role character's `bUseRim` controller -- its state material, like the custom parameters'
  (`controllers.py`).
* Anything else (a controller on a part without the fire dissolve, the kinds `controller_index.unbuilt_kinds` lists
  for the model) is reported, not built.

**None** returns every moved part to the model's own slot material, the dissolved parts to their values before and the
buff-state parts to their plain material.
"""

import functools
import json
import re
from pathlib import Path
from types import SimpleNamespace

import bpy

from ..core import json_read, naming

GROUP_TYPE = "PD_CharacterControllerDataGroup_C"
CONTAINER = "KuroMaterialContainerDataCache"
REPLACE_BASE = "EKuroCharacterControllerApplyType::ReplaceBaseMaterials"
REPLACE = "EKuroCharacterControllerApplyType::ReplaceMaterial"
# Outline, see-through and face-shadow replacements follow their part; a move never targets them.
SIDE_SUFFIXES = ("_OL", "_HET", "_HETA", "_FS")
PHASE = "LoopCurve"
STATE_PROPERTY = "ww_controller_state"          # on the armature: the group shown, or NONE
SNAPSHOT_PROPERTY = "ww_controller_snapshot"    # on a fire-dissolve material: its inputs before a state
NOISE_KEY, IMAGE_KEY = "__noise_uv", "__image"   # the snapshot's noise UV map and E_ image
NONE = "NONE"
CHANNELS = {"R": ((1.0, 0.0, 0.0), 0.0), "G": ((0.0, 1.0, 0.0), 0.0), "B": ((0.0, 0.0, 1.0), 0.0),
            "A": ((0.0, 0.0, 0.0), 1.0)}
DISSOLVE_SOCKETS = {"DissolveSmooth": "E_Dissolve_Smooth", "DissolveColor": "E_Dissolve_Emission"}


# ---------------------------------------------------------------------- reading

def export_root(armature):
    from ..core import pipeline
    from . import state_switch
    model = state_switch.model_path_of(armature)
    return (pipeline.new_context(model, model).export_root, model) if model is not None else (None, None)


def load(path):
    from . import controller_index
    return controller_index.load(path)


def groups(armature):
    """[(group name, [member controller paths])] of the character's controllers (controller_index.for_model, cached
    per model: the panel asks on every redraw)."""
    root, model = export_root(armature)
    return list(model_groups(str(root) if root else "", str(model) if model else ""))


@functools.lru_cache(maxsize=16)
def model_groups(root, model):
    """The `PD_CharacterControllerDataGroup_C` groups, then the lone looks (`lone_looks`)."""
    from . import controller_index
    paths = controller_index.for_model(root, model) if root and model else []
    found = []
    for path in paths:
        entry = load(path)
        if entry is None or entry.get("Type") != GROUP_TYPE:
            continue
        members = []
        for item in entry["Properties"].get("DataMap") or []:
            key = str(item.get("Key") or "")
            package = key.split("'", 1)[1].rsplit("'", 1)[0].rsplit(".", 1)[0] if "'" in key else ""
            if package:
                members.append(Path(root) / (package + ".json"))
        found.append((path.stem, tuple(members)))
    grouped = {p.stem for _name, members in found for p in members}
    found += lone_looks(paths, grouped, model)
    found += lone_dissolves(paths, grouped, model)
    return tuple(found)


def lone_dissolves(paths, grouped, model):
    """[(controller name, (path,))] -- each dissolve controller no group plays that `dissolve_data` can show (fire or
    texture burn) and that reaches a body slot of this model: Lili's `DA_Fx_Lili_Burn`, ChangLi's `DA_Fx_Changli_Up_3`
    ... (the import shows no dissolve; the state turns it on)."""
    from . import controller_index, controllers
    from ..shading import dissolve_data
    slots = controllers.mesh_parts(model)
    found = []
    for path in paths:
        if path.stem in grouped:
            continue
        entry = load(path)
        if entry is None or entry.get("Type") != CONTAINER:
            continue
        properties = entry["Properties"]
        if properties.get("MaterialApplyType") in (REPLACE_BASE, REPLACE):
            continue
        if dissolve_data.kind(properties)[0] is None or not dissolve_data.glows(properties):
            continue
        chosen, _why = controller_index.target_slots(properties, slots, model=model)
        if any(s.startswith(controller_index.MAIN) for s in chosen):
            found.append((path.stem, (path,)))
    # ChangLi's `Changli` and `Changli/20011` folders both hold a `DA_Fx_Changli_Up_3`: a repeated name takes its
    # folder in front, so every state has its own name.
    stems = [name for name, _paths in found]
    return sorted((name if stems.count(name) == 1 else "%s_%s" % (paths_[0].parent.name, name), paths_)
                  for name, paths_ in found)


def replacements_of(properties):
    """The MI names a ReplaceBaseMaterials controller puts on, in its list's order (the list is index-matched to
    the part's material slots, with empty entries for the slots it leaves alone)."""
    return [m["ObjectName"].split("'")[1]
            for m in (properties.get("BaseMaterialReplaceParam") or {}).get("ReplaceBaseMaterials") or []
            if m and "'" in str(m.get("ObjectName"))]


def look_name(name, properties):
    """The look a controller that no group plays belongs to: its name without the slot names its filter lists, so
    the switches one look is split into come back together (`DA_Fx_Luosela_MI_Hair_Switch` with `MI_Hair`,
    `DA_Fx_Luosela_OL_Bangs_Switch` with `OL_Bangs`, ... -> `DA_Fx_Luosela_Switch`)."""
    for part in ((properties.get("Filter") or {}).get("CustomParts") or []):
        if part:
            name = name.replace(str(part), "")
    return re.sub("_+", "_", name).strip("_")


def lone_looks(paths, grouped, model):
    """[(look name, member paths)] -- the model's ReplaceBaseMaterials controllers that no group plays, one look
    per `look_name`, kept when at least one replacement lands on a part of this model (an outline or see-through
    replacement by the part it follows) and the look's moves are not exactly the moves of Toggle State
    (`toggle_moves`): State Switch already shows that look."""
    from . import controllers
    slots = controllers.mesh_parts(model)
    bases = {part_base(mi) for mi in slots.values()}
    looks = {}
    for path in paths:
        if path.stem in grouped:
            continue
        entry = load(path)
        if entry is None or entry.get("Type") != CONTAINER:
            continue
        properties = entry["Properties"]
        if properties.get("MaterialApplyType") != REPLACE_BASE:
            continue
        if not any(part_base(name) in bases for name in replacements_of(properties)):
            continue
        looks.setdefault(look_name(path.stem, properties), []).append(path)
    toggled = toggle_moves(slots, model)
    found = []
    for name, members in sorted(looks.items()):
        moves = look_moves(members, slots)
        if moves and moves == toggled:
            continue                    # the same look as one Toggle State press
        found.append((name, tuple(members)))
    return found


def part_base(name):
    """The base part a material belongs to; an outline or see-through material counts as the part it follows."""
    for suffix in SIDE_SUFFIXES:
        if name.endswith(suffix):
            name = name[:-len(suffix)]
            break
    return base_of(name)


def main_slots(slots):
    """{slot: worn MI} of the main slots (`MI_*`): the parts a look moves. Outline and see-through slots follow."""
    from . import controller_index
    return {slot: mi for slot, mi in slots.items() if slot.startswith(controller_index.MAIN)}


def look_moves(members, slots):
    """{worn MI: replacement} -- what a look's ReplaceBaseMaterials members put on the model's main slots, the
    way `moves_for` matches them (same part base); a replacement equal to the worn MI is no move."""
    worn = list(main_slots(slots).values())
    moves = {}
    for path in members:
        entry = load(path)
        if entry is None or entry["Properties"].get("MaterialApplyType") != REPLACE_BASE:
            continue
        for name in replacements_of(entry["Properties"]):
            if name.endswith(SIDE_SUFFIXES):
                continue
            target = next((mi for mi in worn if base_of(mi) == base_of(name)), None)
            if target is not None and not naming.same_asset(target, name):
                moves.setdefault(target, name)      # the first replacement for a part wins, as in `moves_for`
    return moves


def toggle_moves(slots, model):
    """{worn MI: its Toggle State partner} -- the moves one Toggle State press makes from the import's look."""
    from . import state_switch
    model_dir = Path(model).parent
    worn = main_slots(slots)
    in_use = set(worn.values())
    moves = {}
    for mi in worn.values():
        pair = state_switch.toggle_pair(mi, model_dir, json_read.ModelMaterials(), in_use)
        partner = next((name for name in pair if name != mi), None)
        if partner is not None:
            moves[mi] = partner
    return moves


@functools.lru_cache(maxsize=16)
def model_alternates(root, model):
    """{part base: (materials a ReplaceBaseMaterials controller of this model can put on that part)} -- every
    controller, in a group or alone; outline and see-through replacements left out. The import builds the
    switchable effects (Sparkle, Second, MilkWay) for these, so a controller swap can turn them on. A ReplaceMaterial
    controller's character material (`character_replacement`) counts for the parts its filter reaches, keyed by the
    base of the material each of them wears: its state material is a copy of that part (`controllers.py`)."""
    from . import controller_index, controllers
    found = {}
    slots = None
    for path in controller_index.for_model(root, model) if root and model else []:
        entry = load(path)
        if entry is None or entry.get("Type") != CONTAINER:
            continue
        if entry["Properties"].get("MaterialApplyType") == REPLACE:
            name = character_replacement(entry["Properties"])
            if name is None:
                continue
            slots = controllers.mesh_parts(model) if slots is None else slots
            chosen, _why = controller_index.target_slots(entry["Properties"], slots, model=model)
            for slot in chosen:
                if slot.startswith(controller_index.MAIN) and slots.get(slot):
                    names = found.setdefault(base_of(slots[slot]), [])
                    if name not in names:
                        names.append(name)
            continue
        if entry["Properties"].get("MaterialApplyType") != REPLACE_BASE:
            continue
        for name in replacements_of(entry["Properties"]):
            if name.endswith(SIDE_SUFFIXES):
                continue
            names = found.setdefault(base_of(name), [])
            if name not in names:
                names.append(name)
    return {base: tuple(names) for base, names in found.items()}


CHARACTER_FOLDER = "/Content/Aki/Character/"


def character_replacement(properties):
    """The MI name a ReplaceMaterial controller puts on when it is one of the character folders' materials
    (`Character/Role`, `Character/Weapon`, ...), else None. Effect materials (`Effect/Materials`) are not."""
    param = (properties or {}).get("MaterialReplaceParam") or {}
    reference = param.get("ReplaceMaterial") or {}
    path = str(reference.get("ObjectPath") or "") if isinstance(reference, dict) else str(reference)
    if CHARACTER_FOLDER not in "/" + path.replace("\\", "/"):
        return None
    stem = path.replace("\\", "/").rsplit("/", 1)[-1].split(".", 1)[0]
    return stem or None


def loop_value(holder):
    """A controller value at the Loop phase: its curve's first key when curved, else its constant."""
    curve = (holder or {}).get(PHASE) or {}
    keys = ((curve.get("Curve") or {}).get("EditorCurveData") or {}).get("Keys") or []
    value = keys[0]["Value"] if curve.get("bUseCurve") and keys else curve.get("Constant")
    if isinstance(value, dict):
        return tuple(float(value.get(c, 0.0)) for c in "RGBA")
    return float(value) if isinstance(value, (int, float)) else None


# ---------------------------------------------------------------------- applying

def base_of(source):
    from . import state_switch
    split = state_switch.split_state(source)
    return split[0] if split else source


def moves_for(armature, replacements):
    """{new source: entry} for State Switch: each replacement onto the part with the same base."""
    from . import state_switch
    wanted = {}
    for material, source in state_switch.materials_on(armature):
        target = next((r for r in replacements if base_of(r) == base_of(source)), None)
        if target is not None and not naming.same_asset(target, source):
            wanted[target] = SimpleNamespace(material=material, source=source)
    return wanted


def dissolve_parts(armature, properties, any_part=False):
    """[(object, body material)] of the parts the controller's filter reaches that carry the fire dissolve (all the
    parts it reaches with `any_part`, for an insertion on demand)."""
    from . import controller_index, controllers, state_switch
    from ..shading import fire_dissolve
    model = state_switch.model_path_of(armature)
    slots = controllers.mesh_parts(model)
    chosen, _why = controller_index.target_slots(properties, slots, model=model)
    leaves = {slots.get(p) for p in chosen if slots.get(p)}
    found = []
    for obj in [o for o in armature.children_recursive if o.type == "MESH"]:
        for slot in obj.material_slots:
            material = slot.material
            source = material.get("ww_source") if material else None
            if source and any(naming.same_asset(source, leaf) for leaf in leaves) \
                    and material.node_tree and (any_part or material.node_tree.nodes.get(fire_dissolve.GROUP)):
                found.append((obj, material))
    return found


def snapshot(node):
    return {s.name: (tuple(s.default_value) if hasattr(s.default_value, "__len__") else s.default_value)
            for s in node.inputs if hasattr(s, "default_value") and not s.is_linked}


def write(node, values, report, where):
    from ..shading import values as values_module
    for name, value in values.items():
        socket = node.inputs.get(name)
        if socket is None:
            report.append("%s: no input %s" % (where, name))
            continue
        if not socket.is_linked:
            from ..shading import fire_dissolve
            values_module.set_socket(socket, fire_dissolve.fit(socket, list(value) if isinstance(value, tuple) else value))


def dissolve_values(properties):
    """The controller's dissolve at the Loop phase, as NG_FireDissolve inputs; (inputs, progress, image path, noise
    UV map). A fire or texture-burn controller through `dissolve_data`, else the older by-name reading."""
    from ..shading import dissolve_data
    mapped = dissolve_data.sockets(properties)
    if mapped is not None:
        inputs = dissolve_data.group_values(mapped)
        progress = inputs.pop("E_Dissolve_Progress", None)
        return inputs, progress, mapped["image"], mapped["noise_uv"]
    return dissolve_values_by_name(properties) + (None,)


def dissolve_values_by_name(properties):
    found = {}
    dissolve = properties.get("DissolveParam") or {}
    progress = loop_value(dissolve.get("DissolveProgress"))
    for key, socket in DISSOLVE_SOCKETS.items():
        value = loop_value(dissolve.get(key))
        if value is not None:
            found[socket] = value[:3] if isinstance(value, tuple) else value
    channel = str(dissolve.get("DissolveChannel") or "").rsplit("::", 1)[-1]
    if channel in CHANNELS:
        found["E_Dissolve_Channel RGB"], found["E_Dissolve_Channel A"] = CHANNELS[channel]
    sample = properties.get("TextureSampleParam") or {}
    scale = loop_value(sample.get("TextureScaleAndOffset"))
    if scale is not None:
        found["E_Tex_ScaleAndOffset XY"], found["E_Tex_ScaleAndOffset ZW"] = (scale[0], scale[1], 0.0), \
            (scale[2], scale[3], 0.0)
    speed = loop_value(sample.get("TextureSpeed"))
    if speed is not None:
        found["E_Tex_Speed"] = speed[:3]
    image = (sample.get("MaskTexture") or {}).get("ObjectPath")
    for block in (properties.get("CustomParam") or {}).values():
        for item in block if isinstance(block, list) else []:
            value = loop_value(item.get("Group"))
            if value is None:
                continue
            if isinstance(value, tuple) and item["Name"] == "E_Dissolve_Channel":     # RGBA -> RGB + A
                found["E_Dissolve_Channel RGB"], found["E_Dissolve_Channel A"] = value[:3], value[3]
            else:
                found[item["Name"]] = value[:3] if isinstance(value, tuple) else value
    return found, progress, image


def apply_dissolve(armature, properties, on, report, where):
    """The dissolve of the controller's parts: on at the loop values, or back to the values before. A part the
    controller reaches without the module gets it inserted (off, an identity) first -- a fire or texture-burn
    controller only (`dissolve_data.kind`)."""
    from ..shading import dissolve_data, fire_dissolve
    from . import state_switch
    root, _model = export_root(armature)
    if on and dissolve_data.kind(properties)[0] is not None:
        mapped = dissolve_data.sockets(properties)
        for obj, material in dissolve_parts(armature, properties, any_part=True):
            if material.node_tree.nodes.get(fire_dissolve.GROUP) is None:
                _node, lines = fire_dissolve.attach(
                    obj, material, state_switch.outline_for(armature, material.get("ww_source")),
                    dict(sockets=dissolve_data.group_values(mapped), noise_uv=mapped["noise_uv"] or fire_dissolve.UV3,
                         image=mapped["image"]), root)
                report.extend("%s: %s" % (where, line) for line in lines)
    targets = dissolve_parts(armature, properties)
    if not targets:
        from . import controller_index, controllers
        model = state_switch.model_path_of(armature)
        _chosen, why = controller_index.target_slots(properties, controllers.mesh_parts(model), model=model)
        reason = why or dissolve_data.kind(properties)[1] or "no part it reaches carries the dissolve"
        report.append("%s: %s; not built" % (where, reason))
        return 0
    values, progress, image_path, noise_uv = dissolve_values(properties) if on else ({}, None, None, None)
    if on and progress is None:
        # Changli's Down_4: its LoopCurve has neither a Constant nor bUseCurve (Start ends at 0.2, End starts at 0.2).
        report.append("%s: DissolveProgress has no Loop value; the progress is left as it was" % where)
    for obj, material in targets:
        nodes = [material.node_tree.nodes.get(fire_dissolve.GROUP)]
        outline = state_switch.outline_for(armature, material.get("ww_source"))
        if outline is not None:
            nodes.append(outline.node_tree.nodes.get(fire_dissolve.OUTLINE_PREFIX + fire_dissolve.GROUP))
        for target, node in zip((material, outline), nodes):
            if node is None:
                continue
            prefix = "" if target is material else fire_dissolve.OUTLINE_PREFIX
            noise = target.node_tree.nodes.get(prefix + "E_ Noise UV")
            tex = target.node_tree.nodes.get(prefix + "E_Tex")
            if on:
                if SNAPSHOT_PROPERTY not in target:
                    before = snapshot(node)
                    before[NOISE_KEY] = noise.uv_map if noise is not None else None
                    before[IMAGE_KEY] = tex.image.name if tex is not None and tex.image is not None else None
                    target[SNAPSHOT_PROPERTY] = json.dumps(before)
                write(node, values, report, "%s / %s" % (where, target.name))
                if noise is not None and noise_uv:
                    noise.uv_map = noise_uv
                if tex is not None and image_path:
                    stem = image_path.rsplit(".", 1)[0] if not image_path.endswith(".png") else image_path[:-4]
                    path = Path(root) / (stem + ".png")
                    if path.is_file():
                        tex.image = bpy.data.images.load(str(path), check_existing=True)
                    else:
                        report.append("%s: %s is not in the export" % (where, path.name))
            elif SNAPSHOT_PROPERTY in target:
                before = json.loads(target[SNAPSHOT_PROPERTY])
                uv_map, image = before.pop(NOISE_KEY, None), before.pop(IMAGE_KEY, None)
                write(node, before, report, target.name)
                if noise is not None and uv_map:
                    noise.uv_map = uv_map
                if tex is not None and image in bpy.data.images:
                    tex.image = bpy.data.images[image]
                del target[SNAPSHOT_PROPERTY]
        modifier = fire_dissolve.shared_modifier(obj)
        if modifier is not None:
            fire_dissolve.set_shared(modifier, fire_dissolve.SHARED_USE, bool(on))
            if on and progress is not None:
                fire_dissolve.set_shared(modifier, fire_dissolve.SHARED_INPUT, float(progress))
            obj.update_tag()
    return len(targets)


def built_states(armature):
    """The state keys the import built buff-state materials for on this character's parts."""
    from . import buff_states, controllers
    found = set()
    for obj in buff_states.parts_of(armature):
        found |= set(json.loads(obj.get(controllers.STATES_PROPERTY, "{}")))
    return found


def apply(armature, group_name, report=None):
    """Show `group_name` (or NONE). Returns (parts changed, [report lines])."""
    from . import state_switch
    from ..core.report import Report
    lines, changed = [], 0
    model = state_switch.model_path_of(armature)
    if armature is None or model is None:
        return 0, ["no character model"]
    found = dict(groups(armature))
    previous = str(armature.get(STATE_PROPERTY, NONE))
    members = found.get(group_name, []) if group_name != NONE else []
    # Undo the previous state's dissolves and buff states first. Materials need no undoing: every state is whole
    # (below), so a part the new state does not replace goes back to the model's own material.
    from . import buff_states, controller_index, controllers
    for path in found.get(previous, []) if previous != NONE else []:
        entry = load(path)
        if entry is not None and (entry["Properties"].get("bUseDissolve")):
            apply_dissolve(armature, entry["Properties"], False, lines, path.stem)
    if buff_states.current(armature) != buff_states.NONE:
        buff_states.apply(armature, buff_states.NONE)
    built = built_states(armature)
    replacements, material_keys = [], []
    for path in members:
        entry = load(path)
        if entry is None:
            lines.append("%s is not in the export" % path.name)
            continue
        if entry.get("Type") != CONTAINER:
            lines.append("%s: a %s, not a controller; not built" % (path.stem, entry.get("Type")))
            continue
        properties = entry["Properties"]
        if properties.get("MaterialApplyType") == REPLACE_BASE:
            replacements += replacements_of(properties)
        elif properties.get("MaterialApplyType") == REPLACE or properties.get("bUseCustom") \
                or controllers.rim_state(model, properties):
            # The import built its state materials (a folder state named by the controller).
            if path.stem in built:
                material_keys.append(path.stem)
            elif not properties.get("bUseDissolve"):
                lines.append("%s: %s not built at import (the import report says why)" % (
                    path.stem, "its replacement material" if properties.get("MaterialApplyType") == REPLACE
                    else "its custom parameters" if properties.get("bUseCustom") else "its E rim state"))
        for _flag, label in controller_index.unbuilt_kinds(properties, model):
            lines.append("%s: %s not built (no addon feature yet)" % (path.stem, label))
    # A state is whole: the parts it replaces wear its materials and every other part the model's own slot material,
    # so None, or a group that swaps none, puts every part back. The group's replacements come first, so they win a
    # part over the model's own material (`moves_for` takes the first with the part's base).
    own = {name for name in json_read.character_materials(model, state_switch.parts_of(armature),
                                                          export_root(armature)[0]).slots.values()}
    replacements = replacements + sorted(own)
    report = report if report is not None else Report()
    wanted = moves_for(armature, [r for r in replacements if not r.endswith(SIDE_SUFFIXES)])
    if wanted:
        moved = state_switch.apply_moves(armature, model, wanted, report)
        changed += len(moved)
    for path in members:
        entry = load(path)
        if entry is not None and entry["Properties"].get("bUseDissolve"):
            changed += apply_dissolve(armature, entry["Properties"], True, lines, path.stem)
    if material_keys:
        changed += buff_states.apply(armature, buff_states.KEYS.join(material_keys))
    armature[STATE_PROPERTY] = group_name
    for line in lines:
        report.note("controller state %s: %s" % (group_name, line))
    return changed, lines


# ---------------------------------------------------------------------- UI

def state_items(self, context):
    from ..ui import selection
    armature = selection.chosen_animated()
    items = [(NONE, "None", "The model's own materials, no controller")]
    for name, members in groups(armature) if armature is not None else []:
        items.append((name, name.replace("DA_Fx_Group_", "").replace("DA_Fx_", ""), "Controllers: %s" % ", ".join(p.stem for p in members)))
    return items


class WW_OT_controller_state(bpy.types.Operator):
    """Show one of the character's material-controller groups (a state change, a dissolve), at its Loop phase"""

    bl_idname = "ww.controller_state"
    bl_label = "Controller State"
    bl_options = {"REGISTER", "UNDO"}

    state: bpy.props.EnumProperty(name="Group", items=state_items)

    @classmethod
    def poll(cls, context):
        from ..ui import selection
        armature = selection.chosen_animated()
        return armature is not None and bool(groups(armature))

    def execute(self, context):
        from ..ui import selection
        changed, lines = apply(selection.chosen_animated(), self.state)
        self.report({"INFO"}, "Controller state %s: %d change(s)%s" % (
            self.state, changed, (" -- " + lines[0]) if lines else ""))
        return {"FINISHED"}


CLASSES = (WW_OT_controller_state,)
