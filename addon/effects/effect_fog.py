"""The effect fog of a skill.

* **The source.** A post-process DataAsset (`EffectModelPostProcess_C`) in a placed group with `EnableEffectFog` true
  fills the compendium's scene source: the node `Effect Fog` (group `GN_ES_EffectFog`) inside `GN_ES_VertexFog`, by
  DA field name. One per scene (single source, as the scene's colours): a field the DA leaves out keeps the node's default
  (reported).
* **Curves by `bUseCurve`.** A field whose `bUseCurve` is true is live: `EffectFogSwitch` with Lingyu2's keys sets the
  menu `EffectFogSwitch Curve` to `Lingyu2`; any other live curve keeps its constant, reported. A curve stored
  without `bUseCurve` is dead data (Lingyu2's `FogDensity`): the constant, silently.
* **Which fog.** A cue's fog follows the State list (on with its buff, off with it or with Default) and has no timing
  (`Effect Spawn` 0, `Effect Stop` the node's). A notify's fog is on from its placement, spawn and stop in scene
  seconds from the notify's window. Several on: the highest `WeatherPriority` wins (the game's post-process
  priority), the last picked on a tie; the others are reported.
* **Opt-in**: the Effects section's *Effect Fog* (`Scene.ww_effect_fog`, off) puts `GN_ES_VertexFog`
  last on every placed blended effect object (additive ones too: their tail fogs brightness only; the sky's combiner
  after its join, never a source) and turns `UseVertexFog` on in their materials; opaque and alpha-tested slots are
  left alone. Off removes both.
"""

import json

import bpy

from ..core import modifiers, naming

POSTPROCESS = "EffectModelPostProcess_C"
GROUP = "GN_ES_VertexFog"
SOURCE = "GN_ES_EffectFog"
NODE = "Effect Fog"
ENABLE = "EnableEffectFog"
CURVE_MENU = "EffectFogSwitch Curve"
SPAWN, STOP = "Effect Spawn", "Effect Stop"
PRIORITY = "WeatherPriority"
# Curve-or-constant fields (DA name = socket name); a live curve on any but the switch is not built.
FLOATS = ("EffectFogSwitch", "FogDensity", "FogStartDistance", "FogMaxOpacity", "FogNearColorDistance",
          "FogFarColorDistance", "FogFalloff")
COLOURS = ("FogNearColor", "FogFarColor")
TIMES = ("StartTime", "LoopTime", "EndTime")
OVERRIDES = ("FogDensityOverride", "FogColorOverride")      # built as true
SWITCH = "EffectFogSwitch"
# The curve sets the menu offers: (time, value, interpolation) per key.
CURVE_SETS = {"Lingyu2": ((1.01, 1.0, "RCIM_Linear"), (1.5, 0.0, "RCIM_Linear"))}
CONSTANT = "Constant"
USE_VERTEX_FOG = "UseVertexFog"
RECORDS = "ww_effect_fogs"          # on the scene: JSON [record]
ORDER = "ww_effect_fog_order"       # on the scene: the pick counter (last picked on a tie)
ENABLE_PROPERTY = "ww_effect_fog"   # Scene, the Effects section's checkbox
CUE, NOTIFY = "cue", "notify"


def curve_set(field):
    """The menu item whose keys equal the field's curve, or None."""
    keys = (((field.get("Curve") or {}).get("EditorCurveData") or {}).get("Keys")) or []
    found = tuple((round(float(k.get("Time", 0.0)), 6), round(float(k.get("Value", 0.0)), 6),
                   k.get("InterpMode") or "RCIM_Linear") for k in keys)
    return next((name for name, wanted in CURVE_SETS.items()
                 if found == tuple((round(t, 6), round(v, 6), m) for t, v, m in wanted)), None)


def colour(value):
    if isinstance(value, dict) and all(c in value for c in "RGB"):
        return [float(value[c]) for c in "RGB"] + [float(value.get("A", 1.0))]
    return None


def read(properties, package):
    """A post-process DataAsset's `Properties` -> its fog record, or None when `EnableEffectFog` is not true.
    {name, package, priority, values {socket: value}, notes}."""
    if properties.get(ENABLE) is not True:
        return None
    name = package.rsplit("/", 1)[-1]
    values, notes = {ENABLE: True}, []
    for key in FLOATS + COLOURS:
        field = properties.get(key)
        if not isinstance(field, dict):
            notes.append("%s: %s absent, the node's default" % (name, key))
            continue
        constant = field.get("Constant")
        constant = colour(constant) if key in COLOURS else (
            float(constant) if isinstance(constant, (int, float)) else None)
        if field.get("bUseCurve") is True:
            menu = curve_set(field) if key == SWITCH else None
            if menu is not None:
                values[CURVE_MENU] = menu
            else:
                notes.append("%s: %s's curve is not built (curve set missing), its constant used"
                             % (name, key))
        if constant is None:
            notes.append("%s: %s has no constant, the node's default" % (name, key))
            continue
        values[key] = constant
    for key in TIMES:
        if isinstance(properties.get(key), (int, float)):
            values[key] = float(properties[key])
        else:
            notes.append("%s: %s absent, the node's default" % (name, key))
    for key in OVERRIDES:
        if properties.get(key) is not True:
            notes.append("%s: %s %s, not modelled (built as true)" % (name, key, properties.get(key)))
    priority = properties.get(PRIORITY)
    if not isinstance(priority, (int, float)):
        priority = 0.0          # left out of the export at its class default
    return {"name": name, "package": package, "priority": priority, "values": values, "notes": notes}


# The Fog_MP row's check: the master is rebuilt with this switch at 0, which is what the game's MIs use.
RULE_NONE_ADDED = "color_none_added_zero"
NONE_ADDED = "Dissolve_UseColorNoneAdded"


def master_checks(ctx, master, view, where):
    """Rule `color_none_added_zero` -- `Dissolve_UseColorNoneAdded` must read 0; another value is drawn, reported."""
    from . import row_engine
    value = view.scalars.get(NONE_ADDED) if row_engine.has_rule(master, RULE_NONE_ADDED) else None
    if value is not None and abs(float(value)) > 1e-9:
        row_engine.code(ctx, "warn", "color_none_added_not_decoded", "%s: %s %s; %s is rebuilt at 0 only, drawn "
                        "with it, not verified" % (where, NONE_ADDED, round(float(value), 6), master))


# ---------------------------------------------------------------------- the records

def records(scene):
    try:
        return list(json.loads(scene.get(RECORDS, "[]")))
    except ValueError:
        return []


def store(scene, found):
    scene[RECORDS] = json.dumps(found)


def register(ctx, kind, key, owner, fog, spawn=None, stop=None, active=False):
    """A placed fog: kept on the scene (replacing one of the same key) and the source refreshed. Needs
    `GN_ES_VertexFog` from the compendium; without it the fog is reported, not kept."""
    from . import row_engine
    from .masters import refraction_mp
    for note in fog["notes"]:
        row_engine.code(ctx, "note", "effect_fog_field", note)
    group = refraction_mp.groups_named(ctx, (GROUP,)).get(GROUP)
    if group is None:
        row_engine.code(ctx, "warn", "group_missing", "%s is not in the compendium, so the effect fog of %s is not built"
                        % (GROUP, fog["name"]))
        return None
    # Nothing uses the group while the Effect Fog checkbox is off, and Blender drops unused data on save; the
    # checkbox needs it after the file is reopened.
    group.use_fake_user = True
    found = [r for r in records(ctx.scene) if r["key"] != key]
    record = dict(kind=kind, key=key, owner=owner, name=fog["name"], priority=fog["priority"],
                  values=fog["values"], spawn=spawn, stop=stop, active=active, order=0)
    if active:
        record["order"] = next_order(ctx.scene)
    found.append(record)
    store(ctx.scene, found)
    line = refresh(ctx.scene)
    row_engine.code(ctx, "note", "effect_fog", "%s: %s fog from %s (priority %s)%s; %s" % (
        key, kind, fog["name"], fog["priority"], "" if spawn is None else ", spawn %.3f s%s" % (
            spawn, "" if stop is None else ", stop %.3f s" % stop), line))
    return record


def next_order(scene):
    scene[ORDER] = int(scene.get(ORDER, 0)) + 1
    return scene[ORDER]


def cue_key(owner, cue_id):
    return "%s|%s" % (owner, cue_id)


def switch(armature, cue_ids, on):
    """The State list: the fogs of these cues on this character on or off. Returns True when one changed."""
    scene = bpy.context.scene
    wanted = {cue_key(armature.name, c) for c in cue_ids}
    found, changed = records(scene), False
    for record in found:
        if record["kind"] == CUE and record["key"] in wanted and record["active"] != on:
            record["active"] = on
            record["order"] = next_order(scene) if on else 0
            changed = True
    if changed:
        store(scene, found)
    return changed


def drop(scene, test):
    """Records `test` picks removed (Remove Clip Effects); the source refreshed."""
    found = records(scene)
    kept = [r for r in found if not test(r)]
    if len(kept) != len(found):
        store(scene, kept)
        refresh(scene)
    return len(found) - len(kept)


def source_node():
    group = naming.find(bpy.data.node_groups, GROUP)
    if group is None:
        return None
    return next((n for n in group.nodes if n.type == "GROUP" and n.node_tree is not None
                 and naming.same(n.node_tree.name, SOURCE)), None)


def interface_defaults(tree):
    return {item.name: item.default_value for item in tree.interface.items_tree
            if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT"
            and hasattr(item, "default_value")}


def write(node, values):
    for name, value in values.items():
        socket = node.inputs.get(name)
        if socket is None or socket.is_linked:
            continue
        socket.default_value = value


def winner(scene):
    """(the record that drives the source, [the others on]) -- the highest WeatherPriority, the last picked on a tie."""
    on = [r for r in records(scene) if r["active"]]
    if not on:
        return None, []
    ranked = sorted(on, key=lambda r: (r["priority"] is not None, r["priority"] or 0.0, r["order"]))
    return ranked[-1], ranked[:-1]


def refresh(scene):
    """The source back to its off state, then the winning fog's values. Returns a report line."""
    node = source_node()
    if node is None:
        return "%s is not in the file, nothing written" % GROUP
    write(node, interface_defaults(node.node_tree))
    chosen, others = winner(scene)
    if chosen is None:
        return "Effect Fog off"
    values = dict(chosen["values"])
    if chosen["spawn"] is not None:
        values[SPAWN] = chosen["spawn"]
    if chosen["stop"] is not None:
        values[STOP] = chosen["stop"]
    write(node, values)
    line = "Effect Fog from %s (%s)" % (chosen["name"], chosen["key"])
    if others:
        line += "; not shown, one fog per scene: %s" % ", ".join(
            "%s (priority %s)" % (r["name"], r["priority"]) for r in others)
    return line


def winner_line(scene):
    chosen, others = winner(scene)
    if not others:
        return None
    return "effect fog: %s (priority %s) drives Effect Fog; %s not shown (one fog per scene, the highest " \
           "WeatherPriority wins)" % (chosen["name"], chosen["priority"],
                                      ", ".join("%s (priority %s)" % (r["name"], r["priority"]) for r in others))


# ---------------------------------------------------------------------- the checkbox

def es_materials(obj):
    """The blended effect-master materials an object draws (a combiner's through its sources)."""
    from . import combiner, effect_materials
    found = [s.material for s in obj.material_slots if s.material is not None]
    if obj.get(combiner.COMBINER_PROPERTY):
        modifier = next((m for m in obj.modifiers if m.type == "NODES" and m.node_group is not None
                         and naming.same(m.node_group.name, combiner.GROUP)), None)
        identifier = modifiers.input_identifiers(modifier.node_group).get(combiner.GROUP_INPUT) if modifier else None
        home = modifiers.get_input(modifier, identifier) if identifier else None
        for source in (home.all_objects if home is not None else ()):
            found += [s.material for s in source.material_slots if s.material is not None]
    kept = []
    for material in found:
        node = effect_materials.group_node(material)
        if node is not None and USE_VERTEX_FOG in node.inputs and material.surface_render_method == "BLENDED" \
                and material not in kept:
            kept.append(material)
    return kept


def candidates(scene):
    from . import combiner, placer
    return [o for o in scene.objects if o.type == "MESH" and (o.get(placer.PLACED) or o.get(combiner.COMBINER_PROPERTY))
            and not o.get(combiner.SOURCE_PROPERTY)]


def fog_modifiers(obj):
    return [m for m in obj.modifiers if m.type == "NODES" and m.node_group is not None
            and naming.same(m.node_group.name, GROUP)]


def apply(scene, on=None):
    """`GN_ES_VertexFog` last and `UseVertexFog` on every placed blended effect object (on), or neither (off).
    Returns the number of objects and of materials changed."""
    from . import effect_materials
    on = bool(getattr(scene, ENABLE_PROPERTY, False)) if on is None else on
    group = naming.find(bpy.data.node_groups, GROUP)
    objects, materials = 0, set()
    for obj in candidates(scene):
        drawn = es_materials(obj)
        present = fog_modifiers(obj)
        if on and drawn and group is not None:
            if not present:
                modifier = obj.modifiers.new(GROUP, "NODES")
                modifier.node_group = group
                objects += 1
            modifier = fog_modifiers(obj)[0]
            index = list(obj.modifiers).index(modifier)
            if index != len(obj.modifiers) - 1:
                obj.modifiers.move(index, len(obj.modifiers) - 1)     # last in the stack
            for material in drawn:
                node = effect_materials.group_node(material)
                if not node.inputs[USE_VERTEX_FOG].default_value:
                    node.inputs[USE_VERTEX_FOG].default_value = True
                    materials.add(material.name)
        elif not on:
            for modifier in present:
                modifiers.remove(obj, modifier)
                objects += 1
    if not on:
        for material in bpy.data.materials:
            node = effect_materials.group_node(material) if material.get(effect_materials.MI_PROPERTY) else None
            if node is not None and USE_VERTEX_FOG in node.inputs and node.inputs[USE_VERTEX_FOG].default_value:
                node.inputs[USE_VERTEX_FOG].default_value = False
                materials.add(material.name)
    return objects, len(materials)


def follow(scene):
    """After a placement: new objects get the fog when the checkbox is on."""
    if getattr(scene, ENABLE_PROPERTY, False):
        apply(scene, True)


def checkbox_changed(scene, _context=None):
    apply(scene)
