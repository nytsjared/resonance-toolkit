"""Buff State: switch a character's material buffs.

`controllers.py` builds, for each material-only buff (from the character's cues, such as Lupa's flag: 12071200102
plays `DA_Fx_Lupa_Flag_Diss` + `Flag1_Diss`, or from its `DA_Character` folder), the state materials of the parts it
touches, unassigned; each part object
records `ww_buff_none` (its plain material) and `ww_buff_states` {buff: {material, offset}}. The character armature
keeps the list (`ww_buff_list`) and the current state (`ww_buff_state`, `NONE` by default: the plain MI values).

Choosing a buff puts its material on every part that has one (the others keep their plain material) and moves a
replaced part by its recorded offset, towards the camera; `NONE` undoes both.

A part's outline shell is drawn from the faces wearing the outline modifier's `Main Material`, so that input follows the
material the part shows, and `Outline Material` follows the state's outline copy (a rim state records one as
`outline`), else the plain outline the part had before any state (`ww_buff_none_outline`). The modifier's own
on / off switch (Toggle Outlines) is left as it is.

An outline-swap state (`controllers.finish_controller_outline`) also records the outline modifier's input set and a
live modifier: entering it from a state without one keeps the modifier's inputs (`ww_buff_none_outline_inputs`), resets
every value input but the kept ones to its default and writes the set, and shows the live modifier with the state's
values; leaving it writes the kept inputs back exactly and hides the live modifier. A look change (State Switch) that
rewrites the outline modifier while such a state is shown applies the set again over the new look (`refollow`).

A state marked `outline_off` (a drawn weapon, whose outline slot shows an effect copy object instead) hides the
part's outline modifiers while it is shown, keeping their own viewport / render switches in
`ww_buff_none_outline_shown`; leaving it puts those back exactly.

A live modifier marked `rest_position` (the oil-paint coat) reads Blender's pre-armature copy of the
positions: entering such a state turns the object's `add_rest_position_attribute` on, keeping its own value in
`ww_buff_none_rest_position` once; leaving to a state without it writes that value back.
"""

import json

import bpy
from mathutils import Matrix, Vector

LIST_PROPERTY, STATE_PROPERTY = "ww_buff_list", "ww_buff_state"
NONE = "NONE"
NONE_OUTLINE = "ww_buff_none_outline"       # on a part: the outline material it wears with no state shown
NONE_REST = "ww_buff_none_rest_position"    # on a part: its add_rest_position_attribute before a rest-position state
NONE_OUTLINE_SHOWN = "ww_buff_none_outline_shown"   # on a part: its outline modifiers' switches before an outline-off state


def register_list(ctx, states):
    """Add the buffs that have state materials somewhere under the character armature to its Buff State list.

    Called by `controllers.run` for the `DA_Character` folder's buffs and by the placer for the cues'; each call
    merges into the list. Returns the buffs kept.
    """
    from . import controllers
    armature = getattr(ctx, "armature", None)
    if armature is None or not states:
        return []
    used = set()
    for obj in armature.children_recursive:
        used |= set(json.loads(obj.get(controllers.STATES_PROPERTY, "{}")))
    kept = [s for s in states if str(s["buff"]) in used]
    if not kept:
        return []
    # The list merges: the character's DA_Character states (controllers.run, stage 6) and the cues' (the placer).
    entries = [e for e in listed(armature) if str(e["buff"]) not in {str(s["buff"]) for s in kept}]
    armature[LIST_PROPERTY] = json.dumps(entries + [{"buff": s["buff"], "name": s["name"]} for s in kept])
    armature[STATE_PROPERTY] = NONE
    ctx.report.note("effect: buff states %s (Effects > Buff State); shown: none, the plain MI values"
                    % ", ".join("%s (%s)" % (s["buff"], s["name"]) for s in kept))
    return kept


def listed(armature):
    if armature is None:
        return []
    try:
        return json.loads(armature.get(LIST_PROPERTY, "[]"))
    except ValueError:
        return []


def current(armature):
    return str(armature.get(STATE_PROPERTY, NONE)) if armature is not None else NONE


def parts_of(armature):
    from . import controllers
    return [o for o in armature.children_recursive if o.get(controllers.STATES_PROPERTY)]


KEYS = "|"          # several states at once (a controller group's members): the first a part has wins


def state_of(states, key):
    return next((states[k] for k in str(key).split(KEYS) if k in states), None) or {}


def follow_outline(obj, after):
    """The part's outline modifiers follow its state: `Main Material` the material now shown, `Outline Material` the
    state's outline copy, else the plain outline kept before the first state."""
    from ..core import modifiers
    from ..shading import outlines
    found = outlines.outline_modifiers(obj)
    outlines.sync_time(obj)             # the state may have turned an outline motion on or off
    shown = obj.material_slots[0].material if obj.material_slots else None
    if not found or shown is None:
        return
    if not isinstance(obj.get(NONE_OUTLINE), bpy.types.Material):
        ids = outlines.by_name(found[0].node_group)
        plain = modifiers.get_input(found[0], ids["Outline Material"]) if "Outline Material" in ids else None
        if plain is not None:
            obj[NONE_OUTLINE] = plain
    wanted = bpy.data.materials.get(after.get("outline") or "") if after.get("outline") else obj.get(NONE_OUTLINE)
    for modifier in found:
        ids = outlines.by_name(modifier.node_group)
        if "Main Material" in ids:
            modifiers.set_input(modifier, ids["Main Material"], shown)
        if "Outline Material" in ids and isinstance(wanted, bpy.types.Material):
            modifiers.set_input(modifier, ids["Outline Material"], wanted)
    obj.update_tag()


OUTLINE_SNAPSHOT = "ww_buff_none_outline_inputs"   # on a part: its outline inputs before a state wrote its set
NOT_RESET = ("NodeSocketGeometry", "NodeSocketMaterial", "NodeSocketImage", "NodeSocketObject",
             "NodeSocketCollection", "NodeSocketTexture")
DATABLOCKS = {"NodeSocketMaterial": "materials", "NodeSocketImage": "images", "NodeSocketObject": "objects",
              "NodeSocketCollection": "collections", "NodeSocketTexture": "textures"}
MAIN_MATERIAL = "Main Material"     # follows the shown material (`follow_outline`), never kept or written here


def input_items(group):
    return [i for i in group.interface.items_tree if getattr(i, "item_type", "") == "SOCKET" and i.in_out == "INPUT"]


def stored(value):
    """A modifier input's value as JSON: a datablock by name, a vector as a list."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if hasattr(value, "bl_rna") and hasattr(value, "name"):
        return {"id": value.name}
    return [float(x) for x in value]


def typed(value, socket_type):
    """A stored or recorded value for an input of `socket_type`; a datablock by name (None when it is gone)."""
    if isinstance(value, dict) and "id" in value:
        collection = DATABLOCKS.get(socket_type)
        return getattr(bpy.data, collection).get(value["id"]) if collection else None
    if isinstance(value, list):
        return tuple(value)
    if socket_type == "NodeSocketBool":
        return bool(value)
    if socket_type == "NodeSocketInt":
        return int(round(value))
    if socket_type == "NodeSocketFloat":
        return float(value)
    return value


def snapshot(modifier):
    """{identifier: value} of every input but the geometry and the main material."""
    from ..core import modifiers
    return {i.identifier: stored(modifiers.get_input(modifier, i.identifier)) for i in input_items(modifier.node_group)
            if i.socket_type != "NodeSocketGeometry" and i.name != MAIN_MATERIAL}


def write_set(modifier, wanted):
    """A state's outline input set: every value input but `keep` back to its interface default, then `values` by
    name."""
    from ..core import modifiers
    keep = set(wanted.get("keep") or [])
    items = input_items(modifier.node_group)
    for item in items:
        if item.socket_type in NOT_RESET or item.name in keep:
            continue
        default = item.default_value
        modifiers.set_input(modifier, item.identifier,
                            tuple(default) if hasattr(default, "__len__") and not isinstance(default, str) else default)
    by_name = {i.name: i for i in items}
    for name, value in (wanted.get("values") or {}).items():
        if name in by_name:
            modifiers.set_input(modifier, by_name[name].identifier, typed(value, by_name[name].socket_type))


def restore(modifier, kept, keep):
    """The inputs kept before the state, back exactly (the `keep` ones, which the state never wrote, stay as they are
    now: Refresh Outlines may have changed them since)."""
    from ..core import modifiers
    items = {i.identifier: i for i in input_items(modifier.node_group)}
    for identifier, value in kept.items():
        item = items.get(identifier)
        if item is None or item.name in keep:
            continue
        value = typed(value, item.socket_type)
        if item.socket_type in DATABLOCKS and value is None and kept[identifier] is not None:
            continue                    # the datablock is gone from the file: left as it is
        modifiers.set_input(modifier, identifier, value)


LIVE_LAST = "outline_or_last"       # a live entry's `after`: after the outline modifier, last on a part without one
LIVE_BEFORE = "before_outline"      # a live entry's `position`: directly before the outline modifier


def live_modifier(obj, live, outline):
    """The state's live modifier on `obj`, directly after the outline modifier, or directly before it when the entry's
    `position` is `before_outline` (a stage the outline reads: the Stylized width scale); `outline` None and the
    entry's `after` `outline_or_last`: last in the stack. Added hidden when missing. None when its group is not in the
    file."""
    found = obj.modifiers.get(live["modifier"])
    if found is None or found.type != "NODES":
        group = bpy.data.node_groups.get(live["group"])
        if group is None:
            return None
        found = obj.modifiers.new(live["modifier"], "NODES")
        found.node_group = group
        found.show_viewport = found.show_render = False
    names = [m.name for m in obj.modifiers]
    if outline is None:
        now, wanted = names.index(found.name), len(names) - 1
        if now != wanted and live.get("after") == LIVE_LAST:
            obj.modifiers.move(now, wanted)
        return found
    at, now = names.index(outline.name), names.index(found.name)
    if live.get("position") == LIVE_BEFORE:
        wanted = at if now > at else at - 1
    else:
        wanted = at + 1 if now > at else at
    if now != wanted:
        obj.modifiers.move(now, wanted)
    return found


def add_live_modifiers(obj):
    """Each recorded state's live modifier on `obj`, hidden, once its outline modifier is on (the import); an entry
    whose `after` is `outline_or_last` also on a part without one, last. Returns the names added."""
    from . import controllers
    from ..shading import outlines
    found = outlines.outline_modifiers(obj)
    made = []
    for entry in json.loads(obj.get(controllers.STATES_PROPERTY, "{}")).values():
        live = entry.get("live")
        if not live or (not found and live.get("after") != LIVE_LAST):
            continue
        outline = found[0] if found else None
        if obj.modifiers.get(live["modifier"]) is None and live_modifier(obj, live, outline) is not None:
            made.append(live["modifier"])
    return made


def follow_outline_inputs(obj, before, after):
    """The outline modifiers' input set and the live modifier of an outline-swap state (module docstring)."""
    from ..core import modifiers
    from ..shading import outlines
    found = outlines.outline_modifiers(obj)
    if not found and not any((s.get("live") or {}).get("after") == LIVE_LAST for s in (before, after)):
        return
    wanted = after.get("outline_inputs") if found else None
    if wanted:
        if OUTLINE_SNAPSHOT not in obj:
            obj[OUTLINE_SNAPSHOT] = json.dumps({m.name: snapshot(m) for m in found})
        for modifier in found:
            write_set(modifier, wanted)
    elif found and OUTLINE_SNAPSHOT in obj:
        kept = json.loads(obj[OUTLINE_SNAPSHOT])
        keep = set((before.get("outline_inputs") or {}).get("keep") or [])
        for modifier in found:
            restore(modifier, kept.get(modifier.name) or {}, keep)
        del obj[OUTLINE_SNAPSHOT]
    old, new = before.get("live"), after.get("live")
    if old and (not new or old["modifier"] != new["modifier"]):
        hidden = obj.modifiers.get(old["modifier"])
        if hidden is not None:
            hidden.show_viewport = hidden.show_render = False
    if new:
        shown = live_modifier(obj, new, found[0] if found else None)
        if shown is not None:
            items = {i.name: i for i in input_items(shown.node_group)}
            for name, value in (new.get("inputs") or {}).items():
                if name in items:
                    modifiers.set_input(shown, items[name].identifier, typed(value, items[name].socket_type))
            shown.show_viewport = shown.show_render = True
    follow_rest_position(obj, new)
    obj.update_tag()


def follow_rest_position(obj, live):
    """`add_rest_position_attribute` on while a live modifier that reads `rest_position` is shown, else as it was."""
    if (live or {}).get("rest_position"):
        if NONE_REST not in obj:
            obj[NONE_REST] = int(obj.add_rest_position_attribute)
        obj.add_rest_position_attribute = True
    elif NONE_REST in obj:
        obj.add_rest_position_attribute = bool(obj[NONE_REST])
        del obj[NONE_REST]


def refollow(armature, obj):
    """After a look change rewrote the part's outline modifier: the shown state's input set again, over the new look's
    values, which become the ones kept. True when the part shows such a state."""
    from . import controllers
    after = state_of(json.loads(obj.get(controllers.STATES_PROPERTY, "{}")), current(armature))
    if not after.get("outline_inputs"):
        return False
    if OUTLINE_SNAPSHOT in obj:
        del obj[OUTLINE_SNAPSHOT]
    follow_outline_inputs(obj, after, after)
    follow_outline(obj, after)
    return True


def follow_outline_off(obj, before, after):
    """The part's outline modifiers hidden while an `outline_off` state is shown, their own switches back after."""
    from ..shading import outlines
    if after.get("outline_off") and NONE_OUTLINE_SHOWN not in obj:
        found = outlines.outline_modifiers(obj)
        obj[NONE_OUTLINE_SHOWN] = json.dumps({m.name: [m.show_viewport, m.show_render] for m in found})
        for modifier in found:
            modifier.show_viewport = modifier.show_render = False
    elif not after.get("outline_off") and NONE_OUTLINE_SHOWN in obj:
        for name, (viewport, render) in json.loads(obj[NONE_OUTLINE_SHOWN]).items():
            modifier = obj.modifiers.get(name)
            if modifier is not None:
                modifier.show_viewport, modifier.show_render = bool(viewport), bool(render)
        del obj[NONE_OUTLINE_SHOWN]


HET_IMAGE = "ww_het_image"      # on a material whose MaskHET a state emptied: the image to put back


def het_mask(obj, on):
    """The part's see-through mask on (its image back) or off (the `MaskHET` node emptied, as on a part with no
    `_HET` file), for a state that swaps its `HET_` slot to `MI_Empty` (`DA_Fx_HideEyeHET`)."""
    from ..shading import routing
    for slot in obj.material_slots:
        material = slot.material
        node = material.node_tree.nodes.get(routing.HET_NODE) if material and material.node_tree else None
        if node is None:
            continue
        if not on and node.image is not None:
            material[HET_IMAGE] = node.image
            node.image = None
        elif on and isinstance(material.get(HET_IMAGE), bpy.types.Image):
            node.image = material[HET_IMAGE]
            del material[HET_IMAGE]


def apply(armature, buff):
    """Show `buff` (a buff id as text, several joined by `KEYS`, or `NONE`).
    Returns the number of parts whose material changed."""
    from . import controllers
    if armature is None:
        return 0
    old = current(armature)
    changed = 0
    for obj in parts_of(armature):
        states = json.loads(obj.get(controllers.STATES_PROPERTY, "{}"))
        before = state_of(states, old)
        after = state_of(states, buff)
        if before.get("offset"):
            obj.matrix_world = Matrix.Translation(-Vector(before["offset"])) @ obj.matrix_world
        if after.get("material") and not before.get("material") and obj.material_slots:
            # The part leaves its own material now: keep the material itself, not its name -- State Switch renames
            # a part's material with its look (TaiDaoNv `..Up01..` -> `..Up02..`), so a name can go stale and
            # switching back would leave the part on the effect copy.
            obj[controllers.NONE_MATERIAL] = obj.material_slots[0].material
        if after.get("material"):
            material = bpy.data.materials.get(after["material"])
        else:
            material = obj.get(controllers.NONE_MATERIAL)
            if not isinstance(material, bpy.types.Material):
                name = obj.get(controllers.NONE_PROPERTY)
                material = bpy.data.materials.get(name) if name else None
        if material is not None:
            if any(slot.material != material for slot in obj.material_slots):
                changed += 1                # a part whose material moves (one already on it is not counted)
            for slot in obj.material_slots:
                slot.material = material
        from ..shading import materials
        if obj.get(materials.EMPTY_PROPERTY):
            # A part on M_Empty is shown only while a state gives it a material (Galbrena's MI_Alpha).
            obj.hide_viewport = obj.hide_render = not after.get("material")
        elif after.get("hidden") or before.get("hidden"):
            # A state that swaps the part to MI_Empty (M_Empty) hides it; leaving that state shows it again.
            obj.hide_viewport = obj.hide_render = bool(after.get("hidden"))
        if after.get("het_off") or before.get("het_off"):
            het_mask(obj, not after.get("het_off"))
        from ..shading import see_through
        see_through.follow(obj)         # the part's see-through copies hide and show with it
        follow_outline_inputs(obj, before, after)
        follow_outline(obj, after)
        follow_outline_off(obj, before, after)
        if after.get("offset"):
            obj.matrix_world = Matrix.Translation(Vector(after["offset"])) @ obj.matrix_world
    armature[STATE_PROPERTY] = buff
    from ..shading import env_lights
    env_lights.reapply(armature)
    return changed


def state_items(self, context):
    from ..ui import selection
    armature = selection.chosen_animated()
    items = [(NONE, "None", "The plain material instance values (no buff)")]
    for entry in listed(armature):
        items.append((str(entry["buff"]), "%s  %s" % (entry["buff"], entry["name"]),
                      "Show buff %s's materials (%s)" % (entry["buff"], entry["name"])))
    return items


class WW_OT_buff_state(bpy.types.Operator):
    """Show one of the character's material buffs (a flag burning, a weapon glowing), or none"""

    bl_idname = "ww.buff_state"
    bl_label = "Buff State"
    bl_options = {"REGISTER", "UNDO"}

    state: bpy.props.EnumProperty(name="Buff", items=state_items)

    @classmethod
    def poll(cls, context):
        from ..ui import selection
        return bool(listed(selection.chosen_animated()))

    def execute(self, context):
        from ..ui import selection
        armature = selection.chosen_animated()
        changed = apply(armature, self.state)
        self.report({"INFO"}, "Buff state %s: %d part(s)" % (self.state, changed))
        return {"FINISHED"}
