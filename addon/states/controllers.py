"""Material controllers, as buff states.

A `KuroMaterialContainerDataCache` DataAsset drives an effect at runtime over Start / Loop / End. The game plays one
through a buff: its gameplay cue (`<BP>.ww_cues.json`, `"places": "material"`) names the controller, and the file's
`states` say which buffs play which cues (Lupa: buff 12071200102 plays `DA_Fx_Lupa_Flag_Diss` + `Flag1_Diss`,
12071200101 `Flag_Close`, ...). A static import shows no buff: every model keeps its plain MI values, and the buffs
become **states** a user switches (`buff_states.py`, the Effects section's Buff State):

* `effect_sources.buff_states` lists the character's material-only buffs with their controllers, kept as
  `ctx.buff_states` for the body's own run; a related model's run (`related.shade_one`) gets a copy of the list.
  A standalone import has none.
* For each buff, each controller whose parts (`Filter.CustomParts`, mesh JSON slot names resolved through
  `SkeletalMaterials` to the imported MI) are on this model gets its state material, built and filled with the
  model's others in stage 6 but **not assigned**:
  - `ReplaceMaterial`: the controller's MI with its `ReplaceMaterial*Parameters`, an effect-master copy named by the
    part (`WW_Effect_Qizhi_<Char>`), for the part's object. A replacement from the character folders on the same
    template as the part (Lili's coat `Alpha_Effect01`) is a copy of the part's finished material instead, filled in
    `finish` from the replacement's JSON the way State Switch fills a moved part, with the controller's Loop values
    (`finish_character_replacement`); the import builds the part's switchable effects (Second, Rim, Sparkle, MilkWay)
    switched off for it, so the copy can turn them on;
  - `bUseCustom`: a copy of the part's own material with the `Custom*Parameters` over its values
    (`<copy>__<controller>`). On an effect copy the copy is filled with the others; on a character-shader part
    (Zani's tail `Second_Refine`, Hsin's `Second_ColorTint` and mask swap) it is made from the finished material at
    the end of the value stage (`finish`), the values written by input name and the textures by image node name.
  - `bUseRim` on a monster or a Role character: the same copy plus the controller's E rim (`NG_ERim` and its
    texture sample, `shading/monster/e_rim.py`), Loop values. The part decides: a monster core on a supported monster
    master, or a character core (V1, V2, eye) on a supported character master, whatever the model's kind. Parts that
    are neither (an effect copy), rim-only controllers whose rim is black and hologram controllers get none
    (reported); a copy whose controller also has custom values keeps them when the rim cannot be built (the shader
    files lack the install scripts' groups). A Role controller that reaches a part's outline slot (`OL_x`, or
    `MI_x` with a body-and-outline filter) also gets a copy of that part's outline material with the rim values
    (`<outline>__<controller>`); the part's state records it as `outline`.
  - `ReplaceMaterial` onto outline slots, when the replacement's master row has a `controller_outline` block (the
    crystal outline of `M_Kamola_Ghost_OL`): no material slot changes. The part's own outline modifier shows a
    per-controller copy of the row's template with the row's input set, a store-only modifier after it carries the
    state's opacity, dissolve and anchor (an Empty per model on the root bone); the phase is Loop, or one Start
    sample when the Loop draws nothing (`finish_controller_outline`). The Stylized outline (`M_Stylized_OL`)
    takes the same path: its row maps parameter names onto the reused nodes, puts its live width stage before the
    outline modifier, may name a Start sample per controller, and a `BodyAndOutline` controller also puts the body
    slots on the row's hide material (Buling `_04`).
  - `ReplaceMaterial` onto outline slots, when the replacement's master row has a `controller_outline_coat` block
    (LinNai's oil paint, `M_OilPainting_CM`): no material slot and no outline input changes. Each outlined
    part shows the row's live modifier (`OilPaint Coat`) after its outline with a per-controller copy of the row's
    template, Loop values with every curve held at its last key, and turns `rest_position` on while the state is shown
    (`finish_oilpaint_coat`). A reached slot with no outline (the eye) gets no coat (reported).
  Each part object records `ww_buff_none` (its plain material) and `ww_buff_states` {buff: material, offset, outline}; the
  replaced part's offset is 1 mm towards the scene camera (EEVEE sorts by origin; the game draws the Qi, queue 202,
  after the FX, 200). The offset is a stopgap, not the game's: no draw-order rule covers model parts.
* A controller whose parts are on no part of this model is for another model (silent); some parts but not all:
  `controller_slot_unmatched`. The Loop phase is used (a parameter's curve at 0 s when `bUseCurve`, else its
  `Constant`; a colour curve channel by channel at 0 s).

Runs in stage 6 after `values.run` and before `refraction.run`, which fills the state materials (they sit in
`ctx.json` / `ctx.materials` under `<MI>@<controller>` keys).
"""

import copy
import json
import uuid
from pathlib import Path

import bpy

from ..core import json_read, kinds, naming, package
from ..effects import model_effects, row_engine
from ..shading import routing, values

REPLACE = "EKuroCharacterControllerApplyType::ReplaceMaterial"
PHASE = "Loop"
CONTROLLER_PROPERTY = "ww_controller"
STATES_PROPERTY, NONE_PROPERTY = "ww_buff_states", "ww_buff_none"
NONE_MATERIAL = "ww_buff_none_material"  # the part's own material while a state is on (the material, not its name)
OFFSET = 0.001                          # m, a stopgap until a draw-order rule covers model parts
KEY_SEPARATOR = "@"
COLOR_CURVES = "ColorCurves"
RUN_PROPERTY = "ww_state_copy_run"      # the build that made a state copy; only that build reuses it


def own_copy(ctx, name):
    """The state copy `name` this build already made (several buffs share one controller), or None. A copy of that
    name left by an earlier import, an older build or the same character in another scene is never reused: it was
    filled for other objects, so this build makes its own."""
    run = getattr(ctx, "state_copy_run", None)
    if run is None:
        run = ctx.state_copy_run = uuid.uuid4().hex
    for material in bpy.data.materials:
        if material.get(RUN_PROPERTY) == run and naming.strip_suffix(material.name) == name:
            return material
    return None


def mesh_parts(model_path):
    """{mesh JSON slot name: MI leaf} from the model's own JSON (`SkeletalMaterials`)."""
    from ..effects import effect_sources
    found = {}
    for entry in json_read.load(Path(model_path).with_suffix(".json")) or []:
        if not isinstance(entry, dict):
            continue
        for slot in json_read.material_slots(entry) or []:
            reference = next((slot.get(k) for k in json_read.MATERIAL_KEYS if slot.get(k)), None)
            if slot.get(json_read.SLOT_NAME) and reference:
                found[slot[json_read.SLOT_NAME]] = effect_sources.leaf(effect_sources.norm(reference))
        if found:
            break
    return found


def phase_value(entry, phase):
    """(value, None) or (None, why) -- a parameter's value in `phase`."""
    curve = (entry.get("Group") or {}).get(phase + "Curve") or {}
    if curve.get("bUseCurve"):
        from ..effects import ghost
        data = curve.get("Curve") or {}
        if COLOR_CURVES in data:
            # A colour curve: one curve per channel, each read at 0 s; a channel with no keys reads 0, as the game's
            # curve evaluation does.
            channels = [data.get(COLOR_CURVES if i == 0 else "%s[%d]" % (COLOR_CURVES, i)) or {} for i in range(4)]
            values = [ghost.curve_at(c.get("Keys") or [], 0.0) for c in channels]
            if all(v is None for v in values):
                return None, "a colour curve with no keys"
            return tuple(0.0 if v is None else float(v) for v in values), None
        keys = (data.get("EditorCurveData") or {}).get("Keys")
        if keys is None:
            return None, "a curve with no keys"
        found = ghost.curve_at(keys, 0.0)
        return (found, None) if found is not None else (None, "a curve with no keys")
    constant = curve.get("Constant")
    if isinstance(constant, dict):
        return tuple(float(constant.get(c, 0.0)) for c in "RGBA"), None
    if constant is None:
        return None, "no %s value" % phase
    return float(constant), None


def parameters(holder, prefix, phase):
    """({name: float}, {name: (R, G, B, A)}, [skipped]) of a controller's parameter lists."""
    scalars, colors, skipped = {}, {}, []
    for kind, store in (("Float", scalars), ("Color", colors)):
        for entry in holder.get("%s%sParameters" % (prefix, kind)) or []:
            value, why = phase_value(entry, phase)
            if why:
                skipped.append("%s (%s)" % (entry.get("Name"), why))
            elif entry.get("Name"):
                store[entry["Name"]] = value
    return scalars, colors, skipped


def texture_parameters(holder, prefix, phase):
    """{name: texture object path} of a controller's texture list at `phase`."""
    found = {}
    for entry in holder.get("%sTextureParameters" % prefix) or []:
        path = ((entry.get("Group") or {}).get(phase + "Value") or {}).get("ObjectPath")
        if entry.get("Name") and path:
            found[entry["Name"]] = path
    return found


def imported_for(ctx, part, parts):
    """The imported material names a mesh JSON slot resolves to (by MI leaf, `.NNN` ignored)."""
    mi = parts.get(part)
    if not mi:
        return []
    return [name for name in (getattr(ctx, "parts", None) or {}) if naming.same(name, mi)]


def override(material_json, scalars, colors):
    material_json.scalars.update(scalars)
    material_json.colors.update(colors)


def describe(scalars, colors):
    return ", ".join(["%s %s" % (k, round(v, 4)) for k, v in scalars.items()]
                     + ["%s %s" % (k, tuple(round(c, 4) for c in v[:3])) for k, v in colors.items()])


def new_copy(ctx, name, source_name, controller, template_name=None):
    """A `WW_ES_Master` copy for a state material, registered for the fill (not assigned). `template_name`: the
    compendium template of a master row that is not filled on `WW_ES_Master` (`WW_PBRShadingEffect01_MP`)."""
    from ..shading import heart, materials
    from ..effects import effect_sources
    if template_name is not None:
        template = heart.append_material(ctx, template_name, "effect", "the buff's state materials are not built")
    else:
        template_name = routing.REFRACTION
        template = getattr(ctx, "refraction_template", None) or model_effects.prepare(ctx)
        if template is None:
            # The model has no effect part and the cues are not placed at import: the template comes for the
            # state materials alone (Changli's FightDiss, Lupa's flag).
            template = ctx.refraction_template = heart.append_material(
                ctx, routing.REFRACTION, "effect", "the buff's state materials are not built")
    if template is None:
        row_engine.code(ctx, "warn", "controller_no_template", "%s: no %s template" % (
            effect_sources.leaf(controller), template_name))
        return None
    material = template.copy()
    material.name = name
    material.use_fake_user = True       # unassigned until a state is chosen
    material[materials.TEMPLATE_IMAGES] = materials.template_images(material)
    material[values.TEMPLATE_VALUES] = values.template_values(material, template_name)
    material[materials.SOURCE_PROPERTY] = source_name
    material[CONTROLLER_PROPERTY] = effect_sources.leaf(controller)
    return material


HIDE = "hide"           # replace_material's material for a swap to M_Empty: the part is hidden, no copy built
CHARACTER = "character"  # replace_material's material for a character material: a copy of the part, built in `finish`
CHARACTER_KIND = "controller_character"   # the state item of such a replacement


def character_item(ctx, controller, properties, target, material_json):
    """A ReplaceMaterial controller whose replacement is a character material on the same template as the part it
    replaces (Lili's `ClothLight_01`: the coat's `Alpha_Effect01`): queue its state for `finish`, which copies the
    part's finished material and fills the copy from the replacement's JSON with the controller's Loop values over it.
    True when queued; False leaves the replacement unbuilt (reported by the caller)."""
    from . import controller_states
    if controller_states.character_replacement(properties) is None or material_json is None \
            or getattr(material_json, "path", None) is None or not character_part(ctx, target):
        return False
    name = material_json.material
    if not routing.part_of(name):
        # A weapon / NPC / prop material's part comes from its slot; the replacement has none of its own, so it takes
        # the part of the slot it goes on (Everbright Polestar's `Effect_05` onto `MI_Sword`).
        routing.register_part(name, routing.part_of(target))
    part_template = routing.template_for(target, ctx.generations.of(target), ctx.json[target])
    if part_template is None or routing.template_for(name, ctx.generations.of(name), material_json) != part_template:
        return False
    scalars, colors, skipped = parameters(properties.get("MaterialReplaceParam") or {}, "ReplaceMaterial", PHASE)
    shown = copy.copy(material_json)
    shown.scalars, shown.colors = dict(material_json.scalars), dict(material_json.colors)
    override(shown, scalars, colors)
    ctx.character_states.append({"kind": CHARACTER_KIND, "buff": None, "controller": controller, "target": target,
                                 "json": shown, "values": (scalars, colors, skipped)})
    return True


def empty_chain(material_json):
    """The JSON's chain reaches `M_Empty` or `M_Effect_Empty`."""
    from ..shading import materials
    if material_json is None:
        return False
    chain = [getattr(material_json, "path", None)] + list(getattr(material_json, "parents", []) or [])
    return any(p is not None and naming.strip_suffix(Path(p).stem) in materials.EMPTY_MASTERS for p in chain)


def replacement_json(ctx, properties):
    """The JSON of the MI a ReplaceMaterial controller puts on, or None."""
    from ..effects import effect_sources
    param = properties.get("MaterialReplaceParam") or {}
    package = effect_sources.norm(param.get("ReplaceMaterial"))
    name = effect_sources.leaf(package) if package else None
    if not name:
        return None
    beside = Path(ctx.export_root) / Path(package).parent if ctx.export_root and "/" in package else None
    if beside is not None and (beside / (name + ".json")).is_file():
        # The controller names its MI by package (Changli's `Effect/Materials/MI_Character/
        # MI_Character_Fire_140001`): read it there, not from the model's folder, which does not have it.
        return json_read.read_material(name, beside, ctx.export_root, ctx.report)
    return json_read.read_material(name, Path(ctx.model_path).parent, ctx.export_root, ctx.report,
                                   getattr(ctx, "model_materials", None))


def het_states(ctx, state, controller, properties, parts):
    """A ReplaceMaterial to `MI_Empty` on see-through side slots (`DA_Fx_HideEyeHET`: `HET_Face`, `HET_Eye`,
    `HETA_Bangs`): the main part's state turns its see-through mask off (`MaskHET` emptied, as on a part with no `_HET`
    file). Returns the parts recorded."""
    from . import controller_index
    from ..effects import effect_sources
    side = controller_index.het_slots(properties, parts)
    if not side or not empty_chain(replacement_json(ctx, properties)):
        return []
    recorded = []
    for slot in side:
        main = controller_index.MAIN + slot.split("_", 1)[1]
        names = imported_for(ctx, main, parts)
        obj = ctx.parts.get(names[0]) if len(names) == 1 else None
        nodes = [s.material.node_tree.nodes.get(routing.HET_NODE) for s in (obj.material_slots if obj else [])
                 if s.material and s.material.node_tree]
        if not any(n is not None and n.image is not None for n in nodes):
            continue                    # no mask to empty (Changli's Bangs: `HETA_Bangs`, no MaskHET image)
        record(obj, state["buff"], None, het_off=True)
        recorded.append(obj.name)
    if recorded:
        row_engine.code(ctx, "note", "controller_het_off", "%s: see-through mask (MaskHET) off on %s (%s on MI_Empty)"
                        % (effect_sources.leaf(controller), ", ".join(recorded), ", ".join(side)))
    return recorded


def replace_material(ctx, controller, properties, target, slot=None, values=None):
    """The controller's MI for the part `target`, filled with its parameters. (key, material) or None. `slot`: the
    mesh slot the controller filters on, which names the copy when `target` is a shared MI with no part of its own
    (Galbrena's `MI_Alpha` slot wears the library's `MI_Eye_OL`: `WW_Effect_Alpha_Galbrena`). `values`: the
    (scalars, colors, skipped) of one Start sample (a combined hologram State's GhostBody, `hologram_state`) in place
    of the Loop values; such a copy is made per part."""
    from ..effects import effect_sources
    param = properties.get("MaterialReplaceParam") or {}
    name = effect_sources.leaf(effect_sources.norm(param.get("ReplaceMaterial")))
    if not name:
        row_engine.code(ctx, "warn", "controller_no_material", "%s: ReplaceMaterial names no material"
                        % effect_sources.leaf(controller))
        return None
    from . import absorbed_state
    absorbed_json = replacement_json(ctx, properties)
    absorbed = absorbed_state.row_for(absorbed_json)
    if absorbed is not None:
        # The replacement's master row places its own per-part copy and live modifier (the Absorbed ghost).
        return absorbed_state.replace(ctx, controller, properties, target, slot, absorbed_json, absorbed)
    key = name + KEY_SEPARATOR + effect_sources.leaf(controller) + (KEY_SEPARATOR + target if values is not None else "")
    if key in ctx.materials:
        return key, ctx.materials[key]
    material_json = replacement_json(ctx, properties)
    if empty_chain(material_json):
        # `MI_Empty` (`M_Empty`: no parameters, no expressions, no compiled shader) draws nothing: the controller
        # hides the part while its state is on (LinNai's HideCloak, Daniya's UI dissolve, Galbrena's HiddenLoop).
        row_engine.code(ctx, "note", "controller_hide", "%s (%s phase): %s hides %s (M_Empty draws nothing)" % (
            effect_sources.leaf(controller), PHASE, name, target))
        return key, HIDE
    from ..effects.masters import pbr_effect
    own_template = pbr_effect.TEMPLATE if pbr_effect.replaces(material_json) else None
    if not routing.is_es_master(material_json) and own_template is None:
        if values is None and character_item(ctx, controller, properties, target, material_json):
            return key, CHARACTER
        row_engine.code(ctx, "note", "controller_not_decoded", "%s: %s is not an effect master; this buff's "
                        "replacement is not built" % (effect_sources.leaf(controller), name))
        return None
    scalars, colors, skipped = values if values is not None else parameters(param, "ReplaceMaterial", PHASE)
    scalars, colors = kept_mi_values(ctx, controller, material_json, scalars, colors)
    override(material_json, scalars, colors)
    # Not a slot of the model: named by the part it goes on (`WW_Effect_Qizhi_<Char>`).
    new_name = routing.new_name_for(target, ctx.character, ctx.generations.of(target), material_json)
    if own_template is not None and routing.part_of(target):
        # A copy of the master row's own template (not an effect copy by the name rules): named after its controller.
        new_name = "WW_Effect_%s_%s__%s" % (routing.part_of(target), ctx.character, effect_sources.leaf(controller))
    if new_name is None and slot and routing.slot_part(slot):
        # Several controllers swap the one slot (Alpha_01, Alpha_02): each copy named after its controller.
        new_name = "WW_Effect_%s_%s__%s" % (routing.slot_part(slot), ctx.character, effect_sources.leaf(controller))
    if new_name is None:
        row_engine.code(ctx, "warn", "controller_no_template", "%s: no copy name for %s on %s"
                        % (effect_sources.leaf(controller), name, target))
        return None
    material = new_copy(ctx, new_name, name, controller, own_template)
    if material is None:
        return None
    ctx.json[key], ctx.materials[key] = material_json, material
    row_engine.code(ctx, "note", "controller_replace", "%s (%s phase): %s for %s%s%s" % (
        effect_sources.leaf(controller), PHASE, material.name, target,
        "; " + describe(scalars, colors) if scalars or colors else "",
        "; not applied: " + ", ".join(skipped) if skipped else ""))
    return key, material


KEEP_MI = "controller_keep"     # a map row's parameters the state takes from the MI, not from the controller


def kept_mi_values(ctx, controller, material_json, scalars, colors):
    """(scalars, colors) without the parameters the replacement's map row keeps at the MI's value (`controller_keep`:
    the controller's phase value is not applied; the input stays editable on the copy), reported."""
    from ..effects import effect_sources
    _master, row = routing.map_row(material_json)
    keep = set((row or {}).get(KEEP_MI) or ())
    dropped_scalars = {k: v for k, v in scalars.items() if k in keep}
    dropped_colors = {k: v for k, v in colors.items() if k in keep}
    if not dropped_scalars and not dropped_colors:
        return scalars, colors
    row_engine.code(ctx, "note", "controller_keep_mi", "%s: %s kept at the MI's value; the controller's %s value (%s) "
                    "is not applied" % (effect_sources.leaf(controller), ", ".join(sorted(set(dropped_scalars)
                                                                                      | set(dropped_colors))),
                                        PHASE, describe(dropped_scalars, dropped_colors)))
    return ({k: v for k, v in scalars.items() if k not in keep}, {k: v for k, v in colors.items() if k not in keep})


def custom_material(ctx, controller, properties, target):
    """The part's own material with the controller's custom parameters. (key, material) or None."""
    from ..effects import effect_sources
    key = target + KEY_SEPARATOR + effect_sources.leaf(controller)
    if key in ctx.materials:
        return key, ctx.materials[key]
    own, plain = ctx.json.get(target), ctx.materials.get(target)
    if own is None or plain is None or not routing.is_es_master(own):
        # A character-shader part (the body's Debuff, the tail's dissolve): controllers do not support it.
        row_engine.code(ctx, "note", "controller_not_decoded", "%s: %s is not an effect copy; this buff's "
                        "custom parameters on it are not built" % (effect_sources.leaf(controller), target))
        return None
    scalars, colors, skipped = parameters(properties.get("CustomParam") or {}, "Custom", PHASE)
    material_json = copy.copy(own)
    material_json.scalars, material_json.colors = dict(own.scalars), dict(own.colors)
    override(material_json, scalars, colors)
    material = new_copy(ctx, "%s__%s" % (naming.strip_suffix(plain.name), effect_sources.leaf(controller)), target,
                        controller)
    if material is None:
        return None
    ctx.json[key], ctx.materials[key] = material_json, material
    row_engine.code(ctx, "note", "controller_custom", "%s (%s phase): %s for %s: %s%s" % (
        effect_sources.leaf(controller), PHASE, material.name, target, describe(scalars, colors) or "nothing",
        "; not applied: " + ", ".join(skipped) if skipped else ""))
    return key, material


def towards_camera(ctx, obj):
    """The world-space step that brings `obj` `OFFSET` m nearer the scene camera, or None."""
    scene = getattr(ctx, "scene", None)
    camera = scene.camera if scene is not None else None
    if camera is None:
        row_engine.code(ctx, "warn", "controller_order", "%s: no scene camera, so its state material is not moved "
                        "%s m towards it (it may draw under the FX parts)" % (obj.name, OFFSET))
        return None
    bpy.context.view_layer.update()
    towards = camera.matrix_world.translation - obj.matrix_world.translation
    return list(towards.normalized() * OFFSET) if towards.length > 1e-9 else None


GROUP = "PD_CharacterControllerDataGroup_C"


def expanded(ctx, controllers):
    """A state's controllers with each controller group (`PD_CharacterControllerDataGroup_C`, Galbrena's
    `DA_Fx_Group_Moren_Buff`) replaced by its members, in order, each once."""
    from ..effects import effect_sources
    found = []
    for controller in controllers or []:
        exports = effect_sources.load_package(ctx.export_root, controller) or []
        group = next((e for e in exports if isinstance(e, dict) and e.get("Type") == GROUP), None)
        members = [effect_sources.norm(str(item.get("Key") or ""))
                   for item in ((group or {}).get("Properties") or {}).get("DataMap") or []] if group else [controller]
        for member in members:
            if member and member not in found:
                found.append(member)
    return found


def record(obj, buff, material, offset=None, outline=None, hidden=False, het_off=False, outline_inputs=None,
           live=None, outline_off=False):
    """The part's state for `buff`: its material (None for an outline-only entry, the part keeps its body material),
    the offset and the outline copy shown with it; `hidden`: the state hides the part (a swap to `M_Empty`);
    `het_off`: the state empties the part's see-through mask (its `HET_` slot swapped to `M_Empty`);
    `outline_inputs`: the outline modifier's inputs the state writes ({"keep": [names], "values": {name: value}}, every
    other value input back to its default); `live`: a modifier shown after the outline while the state is on
    ({"modifier", "group", "inputs": {name: value or {"id": object name}}}); `outline_off`: the state hides the part's
    outline modifiers (a drawn weapon: its outline slot shows the effect copy instead, `weapon_fx.drawn_items`)."""
    states = json.loads(obj.get(STATES_PROPERTY, "{}"))
    entry = states.setdefault(str(buff), {"material": None, "offset": None})
    if hidden:
        entry["hidden"] = True
    if het_off:
        entry["het_off"] = True
    if outline_off:
        entry["outline_off"] = True
    if material is not None:
        entry["material"] = material.name
    if offset is not None:
        entry["offset"] = offset
    if outline is not None:
        entry["outline"] = outline.name
    if outline_inputs is not None:
        entry["outline_inputs"] = outline_inputs
    if live is not None:
        entry["live"] = live
    obj[STATES_PROPERTY] = json.dumps(states)
    if NONE_PROPERTY not in obj and obj.material_slots and obj.material_slots[0].material is not None:
        obj[NONE_PROPERTY] = obj.material_slots[0].material.name


CONTAINER = "KuroMaterialContainerDataCache"
FOLDER_STATE = "DA_Character"           # a state read from the folder, not from a cue's buff


def rim_state(model_path, properties):
    """The controller turns on the E rim of a monster, Role or weapon model: a state the addon builds."""
    return bool(properties.get("bUseRim")) and kinds.kind_of(model_path) in (kinds.MONSTER, kinds.ROLE, kinds.WEAPON)


def caller_parts(ctx):
    """{mesh JSON slot name: MI leaf} of the slots a caller filled itself (`ctx.slot_override`: a mech's part, whose
    mesh names no material); empty for any other model."""
    from ..effects import effect_sources
    given = getattr(ctx, "slot_override", None) or {}
    for entry in (json_read.load(Path(ctx.model_path).with_suffix(".json")) or []) if given else []:
        slots = json_read.material_slots(entry) if isinstance(entry, dict) else None
        if slots:
            return {slot[json_read.SLOT_NAME]: effect_sources.leaf(effect_sources.norm(given[index]))
                    for index, slot in enumerate(slots) if slot.get(json_read.SLOT_NAME) and given.get(index)}
    return {}


def role_model(model_path):
    """A Role character or a weapon: its outline is a character outline (a monster's own outline is left alone)."""
    return kinds.kind_of(model_path) in (kinds.ROLE, kinds.WEAPON)


def folder_states(ctx, parts, taken):
    """The character's own controllers, without a cue to play them: every `ReplaceMaterial`, custom-parameter or
    (monster or Role) E-rim DataAsset `controller_index.for_model` gives the character whose filter reaches a slot of this
    model, one state each, named by the DataAsset. `taken`: the controllers a cue's buff already plays (not listed
    twice). [{buff, name, controllers}]."""
    from . import controller_index
    from ..effects import effect_sources
    found = []
    for path in controller_index.for_model(ctx.export_root, ctx.model_path):
        entry = controller_index.load(path)
        if entry is None or entry.get("Type") != CONTAINER:
            continue
        properties = entry["Properties"]
        if not (properties.get("MaterialApplyType") == REPLACE or properties.get("bUseCustom")
                or rim_state(ctx.model_path, properties)):
            continue
        slots, _why = controller_index.target_slots(properties, parts, component_of(ctx), ctx.model_path)
        if not slots and not controller_index.het_slots(properties, parts):
            continue
        package = effect_sources.norm(path.relative_to(ctx.export_root).with_suffix("").as_posix())
        if package in taken:
            continue
        found.append({"buff": path.stem, "name": FOLDER_STATE, "controllers": [package]})
    from . import hologram_state
    return hologram_state.merge_combined(found)      # a map row's `combined_states` (Aimisi's ghost); Kamola's rows have none


def run(ctx):
    """Stage 6 -- this model's state materials for the character's material buffs (the cues' and the character's
    `DA_Character` folder's). Returns the buffs built."""
    if not getattr(ctx, "parts", None):
        return []
    from ..shading import face_shadow
    from ..effects import effect_sources
    parts = {}
    for model in face_shadow.model_paths(ctx):          # a split character's parts (Kmola's Body + Hair)
        for slot, mi in mesh_parts(model).items():
            parts.setdefault(slot, mi)
    parts.update(caller_parts(ctx))
    cued = list(getattr(ctx, "buff_states", None) or [])
    taken = {effect_sources.norm(c) for s in cued for c in expanded(ctx, s.get("controllers"))}
    own = folder_states(ctx, parts, taken)
    states = cued + own
    if not states:
        return []
    built = []
    for state in states:
        for controller in expanded(ctx, state.get("controllers")):
            exports = effect_sources.load_package(ctx.export_root, controller) or []
            properties = next((e.get("Properties") for e in exports if isinstance(e, dict)
                               and isinstance(e.get("Properties"), dict)), None)
            if properties is None:
                row_engine.code(ctx, "warn", "controller_missing", "%s is not in the export" % controller)
                continue
            from . import controller_index
            targets, _why = controller_index.target_slots(properties, parts, component_of(ctx), ctx.model_path)
            # An outline slot is no part; an extra-section slot (`Effect_1`) is one when it has its overlay object.
            wanted = [t for t in targets if t.startswith(controller_index.MAIN) or extra_part(ctx, t, parts)]
            found = {part: imported_for(ctx, part, parts) for part in wanted}
            hits = {part: names[0] for part, names in found.items() if len(names) == 1}
            replace = properties.get("MaterialApplyType") == REPLACE
            rim = rim_state(ctx.model_path, properties)
            outlined = outline_items(ctx, state["buff"], controller, properties, parts, targets, hits) \
                if rim and not replace else []
            if replace and het_states(ctx, state, controller, properties, parts):
                built.append(str(state["buff"]))
            swapped = outline_swap_items(ctx, state["buff"], controller, properties, parts, targets) if replace else []
            if swapped and swapped[0]["row"].get("body") == "shell":
                # A hologram controller on `BodyAndOutline` replaces the body slots by the live shell (Keep Source off):
                # they do not reach `replace_material`, which would only note `controller_not_decoded`.
                both = (properties.get("Filter") or {}).get("SlotSpecifiedType") == controller_index.SLOT_BOTH
                for item in swapped:
                    item["body"] = both
                hits, wanted = {}, []
            elif swapped and body_hide(swapped[0]["row"], properties):
                # A Stylized controller on `BodyAndOutline` (Buling `_04`): the outline swap plus the body slots on the
                # row's hide material, recorded in `finish` once the material is in the file; they do not reach
                # `replace_material` either.
                for item in swapped:
                    item["hide"] = sorted(set(hits.values()))
                hits, wanted = {}, []
            if swapped:
                # The replacement's master row swaps the outline itself (`controller_outline`): built in `finish`,
                # once the outline copies are filled.
                ctx.character_states.extend(swapped)
                built.append(str(state["buff"]))
            coated = outline_swap_items(ctx, state["buff"], controller, properties, parts, targets, COAT_KIND)                 if replace and not swapped else []
            if coated:
                # The replacement's master row coats the outlined parts (`controller_outline_coat`, the oil paint):
                # built in `finish` (`finish_oilpaint_coat`).
                ctx.character_states.extend(coated)
                built.append(str(state["buff"]))
            shelled = effect_shell_items(ctx, state["buff"], controller, properties, parts, targets) \
                if replace and not swapped and not coated else []
            if shelled:
                built.append(str(state["buff"]))
            from ..shading import weapon_fx
            if replace and weapon_fx.drawn_items(ctx, state["buff"], controller):
                built.append(str(state["buff"]))     # a weapon's drawn copy over its outline slot (`drawn_shells`)
            if not hits and not outlined:
                continue                # the controller is for another model
            if len(hits) < len(wanted):
                # A folder state is not a cue's: the folder also holds the weapon's and the summons' controllers.
                row_engine.code(ctx, "note" if state.get("name") == FOLDER_STATE else "warn",
                                "controller_slot_unmatched", "%s on %s: %s not matched; the "
                                "model's materials are %s" % (
                                    effect_sources.leaf(controller), Path(ctx.model_path).stem,
                                    ", ".join(p for p in wanted if p not in hits), ", ".join(sorted(ctx.parts))))
            if not replace and not properties.get("bUseCustom") and not rim:
                row_engine.code(ctx, "warn", "controller_kind", "%s: neither ReplaceMaterial, custom "
                                "parameters nor an E rim; not used" % effect_sources.leaf(controller))
                continue
            unbuilt = 0
            for slot, target in hits.items():
                if not replace and (rim or not properties.get("bUseDissolve")) and character_part(ctx, target):
                    # Built once the part's own material is finished (`finish`), as a copy of it. A dissolve's
                    # custom parameters go onto the part's own material with the dissolve instead (a rim
                    # controller's copy takes them with the rim; its dissolve is reported).
                    ctx.character_states.append({"buff": state["buff"], "controller": controller,
                                                 "properties": properties, "target": target, "rim": rim})
                    continue
                if rim and not replace:
                    row_engine.code(ctx, "note", "controller_rim_part", "%s: E rim not built on %s: not a supported "
                                    "material (an effect copy)" % (effect_sources.leaf(controller), target))
                    if not properties.get("bUseCustom"):
                        unbuilt += 1
                        continue
                from . import hologram_state
                sample = hologram_state.sample_time(state, controller) if replace else None
                made = (replace_material(ctx, controller, properties, target, slot,
                                         hologram_state.es_values(properties, sample) if sample is not None else None)
                        if replace else custom_material(ctx, controller, properties, target))
                if made is not None and sample is not None and made[1] is not HIDE:
                    hologram_state.note_es(ctx, state, made[0], slot)
                obj = ctx.parts.get(target)
                if made is None or obj is None:
                    continue
                if made[1] is HIDE:
                    record(obj, state["buff"], None, hidden=True)
                    continue
                if made[1] is CHARACTER:
                    ctx.character_states[-1]["buff"] = state["buff"]    # queued by `character_item`, built in `finish`
                    continue
                record(obj, state["buff"], made[1], towards_camera(ctx, obj) if replace else None,
                       live=(getattr(ctx, "absorbed_live", None) or {}).get(made[0]))
            ctx.character_states.extend(outlined)
            if unbuilt == len(hits) and not outlined:
                continue
            built.append(str(state["buff"]))
    if built:
        row_engine.code(ctx, "note", "buff_states", "%s: state materials for buff(s) %s; the plain MI values are "
                        "shown (Effects > Buff State switches)" % (Path(ctx.model_path).stem,
                                                                   ", ".join(sorted(set(built)))))
    ctx.folder_states = own
    if own:
        from . import buff_states
        buff_states.register_list(ctx, own)      # the cues' are registered by the placer (it merges)
    return sorted(set(built))


def extra_part(ctx, slot, parts):
    """The slot's MI is drawn as an extra-section overlay object (`model_effects.extra_sections`)."""
    names = imported_for(ctx, slot, parts)
    obj = ctx.parts.get(names[0]) if len(names) == 1 else None
    return obj is not None and bool(obj.get(model_effects.EXTRA_PROPERTY))


def component_of(ctx):
    """(blueprint package, component) when this model is a related import of a blueprint component, else None."""
    return getattr(ctx, "blueprint_component", None)


# ---------------------------------------------------------------------- effect shell on an undrawn outline slot

SHELL_MODIFIER = "Effect Shell"         # the live `GN_Outlines` a shell state shows (outlines.SHELL_MODIFIER)
SHELL_BLOCK = "outline_slot"            # the replacement's master row block that makes such a controller
SHELL_WIDTHS = ("OutlineClipWidth", "OutlineHoldDistance", "InnerOutlineOffset")


def shell_hosts(ctx, slot, parts):
    """[(material name, part object)] whose section draws the outline slot `slot`: the sections the mesh JSON hangs it
    on (`LODSectionExtraMaterialMap`), and the `MI_x` beside an `OL_x`."""
    from ..shading import face_shadow
    from . import controller_index
    leaves = set()
    for model in face_shadow.model_paths(ctx):
        for host, extras in face_shadow.extra_slots(model).items():
            if any(name == slot for name, _leaf in extras):
                leaves.add(host)
    beside = controller_index.MAIN + slot[len(controller_index.OUTLINE):]
    if parts.get(beside):
        leaves.add(parts[beside])
    found = []
    for name, obj in (getattr(ctx, "parts", None) or {}).items():
        if obj is not None and obj not in [o for _n, o in found] and any(naming.same(name, leaf) for leaf in leaves):
            found.append((name, obj))
    return found


def effect_shell_items(ctx, buff, controller, properties, parts, targets):
    """A ReplaceMaterial onto an outline slot whose replacement's master row has an `outline_slot` block (the
    ForDragon `_Outline` rim on Calbrena's wing `OL_Eye`): the slot draws no outline of its own (`MI_Eye_OL`), so the
    state shows a live `GN_Outlines` (`Effect Shell`, last in the stack) on each part whose section carries the slot,
    with the controller's copy of the replacement MI as `Outline Material` (`Rim Normal Flip` on), the MI chain's
    widths and the row's `UseVertexNormal`; the part keeps its own material. Only on the models the block lists
    (`shell_models`); elsewhere reported. Returns the parts recorded."""
    from . import controller_index
    from ..effects import effect_materials, effect_sources
    from ..effects.masters import fordragon
    from ..shading import outlines
    slots = controller_index.outline_slots(properties, parts, targets)
    if not slots:
        return []
    material_json = replacement_json(ctx, properties)
    master, row = routing.map_row(material_json)
    block = (row or {}).get(SHELL_BLOCK)
    if not isinstance(block, dict) or not effect_sources.filled((row or {}).get("status")):
        return []
    leaf = effect_sources.leaf(controller)
    model = Path(str(ctx.model_path)).stem
    if model.lower() not in {m.lower() for m in block.get("shell_models") or ()}:
        row_engine.code(ctx, "note", "controller_shell_model", "%s: %s on %s -- the effect shell is built only on %s"
                        % (leaf, ", ".join(slots), model, ", ".join(block.get("shell_models") or ()) or "no model"))
        return []
    view = effect_materials.merged(material_json)
    recorded = []
    for slot in slots:
        hosts = shell_hosts(ctx, slot, parts)
        if not hosts:
            row_engine.code(ctx, "note", "controller_shell_no_part", "%s: no part carries %s" % (leaf, slot))
            continue
        made = replace_material(ctx, controller, properties, hosts[0][0], slot)
        if made is None or made[1] is HIDE:
            continue
        shell = made[1]
        shell[fordragon.SHELL] = True           # filled in stage 6 with `Rim Normal Flip` on
        outlines.view_width_on(shell, ctx.shader_blend)
        # Named after the slot and its controller: several controllers swap the one slot (Rim_02, _Seq, Stand1).
        shell.name = "WW_Effect_%s_%s__%s" % (controller_index.slot_part(slot), ctx.character, leaf)
        inputs = dict(outlines.GN_FIXED)
        inputs.update({name: float(view.scalars[name]) for name in SHELL_WIDTHS if name in view.scalars})
        width, height = outlines.view_size(ctx.scene)
        inputs.update({"Outline Material": {"id": shell.name}, "ViewSizeX": width, "ViewSizeY": height,
                       outlines.VERTEX_NORMAL: fordragon.vertex_normal(master, ctx.model_path)})
        for _name, obj in hosts:
            shown = obj.material_slots[0].material if obj.material_slots else None
            live = {"modifier": SHELL_MODIFIER, "group": outlines.GN_GROUP, "after": "outline_or_last",
                    "inputs": dict(inputs, **({"Main Material": {"id": shown.name}} if shown is not None else {}))}
            record(obj, buff, None, live=live)
            recorded.append(obj.name)
        row_engine.code(ctx, "note", "controller_effect_shell", "%s (%s phase): %s on %s, the %s shell of %s"
                        % (leaf, PHASE, shell.name, slot, outlines.GN_GROUP, ", ".join(o.name for _n, o in hosts)))
    return recorded


def character_part(ctx, target):
    """The part wears a character-shader material (not an effect copy)."""
    own, plain = ctx.json.get(target), ctx.materials.get(target)
    return own is not None and plain is not None and not routing.is_es_master(own)


def outline_items(ctx, buff, controller, properties, parts, targets, hits):
    """The state items for the outline slots a rim controller reaches: one per outline copy (`ctx.outlines`) whose OL
    MI a targeted outline slot names. `target`: the body source the copy outlines that the controller also names, else
    the copy's first; `sources`: the body sources whose objects take the state. An outline slot with no copy is
    reported on a Role model (a monster's outline slots are left alone)."""
    from . import controller_index
    from ..effects import effect_sources
    from ..shading import outlines
    from ..shading.monster import e_rim
    found = []
    for slot in controller_index.outline_slots(properties, parts, targets):
        copy = next((c for c in (getattr(ctx, "outlines", None) or {}).values()
                     if naming.same(c.get(outlines.SOURCE_PROPERTY, ""), parts.get(slot, ""))), None)
        if copy is None:
            if role_model(ctx.model_path):
                row_engine.code(ctx, "note", "controller_rim_part", "%s: E rim not built on %s: no outline copy for it"
                                % (effect_sources.leaf(controller), slot))
            continue
        if any(item["outline"] == copy for item in found):
            continue
        if not role_model(ctx.model_path) and e_rim.outline_why((getattr(ctx, "outline_chains", None) or {}).get(
                next(iter(copy.get(outlines.FOR_PROPERTY) or []), None))):
            continue                    # a monster's own outline: not built
        bodies = [b for b in list(copy.get(outlines.FOR_PROPERTY) or []) if b in ctx.parts]
        named = [b for b in bodies if b in hits.values()]
        if not bodies:
            continue
        found.append({"buff": buff, "controller": controller, "properties": properties, "target": (named or bodies)[0],
                      "sources": named or bodies, "rim": True, "outline": copy})
    return found


def group_nodes(material):
    return [n for n in material.node_tree.nodes if n.type == "GROUP" and n.node_tree is not None]


def write_custom(ctx, material, scalars, colors, images):
    """The controller's custom parameters onto a character material, by input name on its group nodes (a colour's
    alpha into `<name> A` where the group splits it) and by image node name. Returns the names not written."""
    from ..shading import second_rim, textures
    missed = []
    for name, value in list(scalars.items()) + list(colors.items()):
        hit = False
        for node in group_nodes(material):
            if second_rim.put(node, name, value):
                hit = True
                if isinstance(value, tuple) and len(value) == 4:
                    second_rim.put(node, name + " A", value[3])
        if not hit:
            missed.append(name)
    model_dir = Path(ctx.model_path).parent if ctx.model_path else None
    for name, written in images.items():
        image_nodes = [n for n in material.node_tree.nodes if n.type == "TEX_IMAGE"
                       and naming.strip_suffix(n.name) == name]
        path = json_read.resolve_texture(written, ctx.export_root, model_dir)
        if not image_nodes or path is None:
            missed.append("%s (%s)" % (name, "no image node" if not image_nodes else "not in the export"))
            continue
        image = textures.load_image(path, ctx.report)
        if image is None:
            missed.append("%s (%s would not load)" % (name, path.name))
            continue
        textures.apply_settings(image, path, ctx.report)
        for node in image_nodes:
            node.image = image
    return missed


def rim_plan(ctx, item, plain, custom, leaf):
    """What the E rim does for one state item: (rim on, source problem or None, skip the state, silence only).

    `silence only`: a Custom copy whose Loop rim is black gets no rim nodes, but the game's black rim replaces the
    Nightmare rim, so the copy's `NightmareRimIntensity` is 0 and nothing else changes.

    The rim is off for a hologram controller, a part that is no supported monster or character material, and a Custom controller whose
    Loop rim is black as constants (its copy is then the custom copy alone). A rim-only controller with a black Loop rim
    builds no state. With the rim still on, the shader files must hold what it needs (checked before any copy, so
    nothing is left behind)."""
    from ..shading.monster import e_rim
    properties, target = item["properties"], item["target"]
    if e_rim.is_hologram(properties):
        row_engine.code(ctx, "note", "controller_rim_hologram", "%s: a hologram controller; its rim is the Hologram "
                        "mode's" % leaf)
        return False, None, not custom, False
    why = e_rim.part_why(ctx.json.get(target), plain)
    if why:
        row_engine.code(ctx, "note", "controller_rim_part", "%s: E rim not built on %s: %s" % (leaf, target, why))
        return False, None, not custom, False
    if custom and e_rim.is_black(properties, constants_only=True):
        row_engine.code(ctx, "note", "controller_rim_black", "%s: Loop E rim black; the custom copy only" % leaf)
        return False, None, False, True
    if not custom and e_rim.is_black(properties):
        row_engine.code(ctx, "note", "controller_rim_black", "%s: its Loop E rim is black and it has no custom "
                        "values; no state" % leaf)
        return False, None, True, False
    return True, e_rim.missing(ctx, plain), False, False


def add_rim(ctx, material, item, obj, leaf, target, skipped, custom):
    """The rim fragment on the state copy `material`. Returns (the text for the state's note, copy removed): when the
    fragment is refused a Custom copy stays without it (reported), a rim-only copy is removed."""
    from ..shading.monster import e_rim
    groups, _why = e_rim.sources(ctx)
    properties = item["properties"]
    model_dir = Path(ctx.model_path).parent if ctx.model_path else None
    node, notes = e_rim.add(material, properties, obj, groups, ctx.export_root, model_dir)
    if node is None:
        reason = notes[0][2] if notes else "the rim could not be built"
        if custom:
            row_engine.code(ctx, "warn", "controller_rim_not_built", "%s on %s: E rim not built: %s" % (
                leaf, target, reason))
            return "", False
        row_engine.code(ctx, "warn", "controller_rim_refused", "%s on %s: %s; this state is not built" % (
            leaf, target, reason))
        bpy.data.materials.remove(material)
        return "", True
    for level, code, message in notes:
        if code == "controller_rim_skipped":
            skipped.append(message.split(": ", 1)[-1])
        else:
            row_engine.code(ctx, level, code, "%s: %s" % (leaf, message))
    rim, uv, sample, _skipped = e_rim.values(properties)
    image = json_read.clean_texture_path(sample["texture"]).rsplit("/", 1)[-1] if sample is not None else "no texture"
    return "; E rim: colour (%s) x %s, range %s, %s, rotation %s deg" % (
        ", ".join(str(round(c, 4)) for c in rim["E_Rim_RimColor"][:3]), round(rim["E_Rim_Intensity"], 4),
        round(rim["E_Rim_RimRange"], 4), image, round((uv or {}).get("Rotation", 0.0) * 360.0, 4)), False


def finish_outline(ctx, item):
    """A rim controller's outline copy: a copy of the part's outline material (`<outline>__<controller>`) with the rim
    values on its outline group, recorded on the part objects the outline belongs to. True when it was built. The
    cases that give the body no rim (a hologram controller, a black rim) give no outline either; a refusal removes
    the copy."""
    from ..effects import effect_sources
    from ..importer import mesh_split
    from ..shading.monster import e_rim
    controller, plain, properties = item["controller"], item["outline"], item["properties"]
    leaf = effect_sources.leaf(controller)
    scalars, colors, _skipped = parameters(properties.get("CustomParam") or {}, "Custom", PHASE)
    custom = bool(scalars or colors or texture_parameters(properties.get("CustomParam") or {}, "Custom", PHASE))
    if e_rim.is_hologram(properties):
        row_engine.code(ctx, "note", "controller_rim_hologram", "%s: a hologram controller; no rim on %s" % (leaf, plain.name))
        return False
    if e_rim.is_black(properties, constants_only=custom):
        row_engine.code(ctx, "note", "controller_rim_black", "%s: Loop E rim black; no outline copy for %s" % (leaf, plain.name))
        return False
    why = e_rim.outline_why((getattr(ctx, "outline_chains", None) or {}).get(item["target"]))
    if why:
        row_engine.code(ctx, "note", "controller_rim_part", "%s: E rim not built on %s: %s" % (leaf, plain.name, why))
        return False
    # The outline carries the rim of the body part it belongs to: the part must take the rim and the shader files hold
    # what it needs (otherwise the shell would glow on a body that does not).
    body = ctx.materials.get(item["target"])
    why = e_rim.part_why(ctx.json.get(item["target"]), body)
    if why:
        row_engine.code(ctx, "note", "controller_rim_part", "%s: E rim not built on %s: its body %s" % (leaf, plain.name, why))
        return False
    problem = e_rim.missing(ctx, body)
    if problem is not None:
        row_engine.code(ctx, "warn", "controller_rim_refused", "%s on %s: %s; %s; no outline copy" % (
            leaf, plain.name, problem[0], e_rim.UPDATE_HINTS[problem[1]]))
        return False
    groups, _why = e_rim.sources(ctx)
    objects = [obj for obj in (mesh_split.object_for(ctx, source) for source in item["sources"]) if obj is not None]
    if not objects:
        return False
    name = "%s__%s" % (naming.strip_suffix(plain.name), leaf)
    material = own_copy(ctx, name)
    if material is None:
        material = plain.copy()
        material.name = name
        material[RUN_PROPERTY] = ctx.state_copy_run
        material.use_fake_user = True           # unused until a state is chosen
        material[CONTROLLER_PROPERTY] = leaf
        model_dir = Path(ctx.model_path).parent if ctx.model_path else None
        node, notes = e_rim.add_outline(material, properties, objects[0], groups, ctx.export_root, model_dir)
        if node is None:
            level, code, message = notes[0] if notes else ("warn", "controller_rim_refused", "the rim could not be built")
            row_engine.code(ctx, level, code, "%s on %s: %s; the outline is not built" % (leaf, plain.name, message))
            bpy.data.materials.remove(material)
            return False
        for level, code, message in notes:
            row_engine.code(ctx, level, code, "%s: %s" % (leaf, message))
    for obj in objects:
        record(obj, item["buff"], None, outline=material)
    row_engine.code(ctx, "note", "controller_rim_outline", "%s (%s phase): %s for %s: E rim on the outline" % (
        leaf, PHASE, material.name, ", ".join(sorted(item["sources"]))))
    return True


def finish_character_replacement(ctx, item):
    """A ReplaceMaterial controller's character material (`character_item`): a copy of the part's finished material
    (`<material>__<controller>`, every effect the part has) filled from the replacement's JSON, with the controller's
    Loop values over it, the way State Switch fills a moved part (`state_switch.refill`); recorded on the part like any
    state material, with no camera offset (it is the part's own shader). True when it was built."""
    from ..effects import effect_sources
    from ..shading import materials
    controller, target = item["controller"], item["target"]
    plain, obj = ctx.materials.get(target), ctx.parts.get(target)
    if plain is None or obj is None:
        return False
    leaf = effect_sources.leaf(controller)
    shown = item["json"]
    name = "%s__%s" % (naming.strip_suffix(plain.name), leaf)
    material = own_copy(ctx, name)
    if material is None:
        material = plain.copy()
        material.name = name
        material[RUN_PROPERTY] = ctx.state_copy_run
        material.use_fake_user = True           # unassigned until a state is chosen
        material[materials.SOURCE_PROPERTY] = plain.get(materials.SOURCE_PROPERTY, target)
        material[CONTROLLER_PROPERTY] = leaf
        from ..shading import heart
        heart.separate(material)
        refill_copy(ctx, target, shown, material)
        scalars, colors, skipped = item["values"]
        row_engine.code(ctx, "note", "controller_replace_character", "%s (%s phase): %s for %s, a copy of the part "
                        "filled from %s%s%s" % (leaf, PHASE, material.name, target, shown.material,
                                                "; " + describe(scalars, colors) if scalars or colors else "",
                                                "; not applied: " + ", ".join(skipped) if skipped else ""))
    record(obj, item["buff"], material)
    return True


def refill_copy(ctx, target, shown, material):
    """Fill `material` (a copy of the part `target`) from the JSON `shown`, in a context standing in for a State Switch
    move: the character's worn materials with `target` swapped to `shown`, the generations decided from them."""
    from . import state_switch
    sub = copy.copy(ctx)
    name = shown.material
    sub.json = {(name if n == target else n): (shown if n == target else ctx.json[n])
                for n in getattr(ctx, "parts", None) or {} if n in ctx.json}
    sub.generations = json_read.decide_generations(
        sub.json, per_material=kinds.kind_of(ctx.model_path) != kinds.ROLE)
    sub.materials = {name: material}
    sub.plan = None             # the import's plan knows the part by its own textures, not the replacement's
    sub.outlines = {}
    # The part's own fill already noted its textures and effects: only the copy's warnings reach the report.
    from ..core.report import Report
    sub.report = Report()
    state_switch.refill(sub, sub.report)
    for category, message in sub.report.warnings:
        ctx.report.warn(category, message)


def finish(ctx):
    """The custom-parameter states of character-shader parts, once their own materials are finished: a copy of the
    part's material (`<material>__<controller>`) with the controller's Loop values over it, recorded on the part like
    any state material. Runs at the end of the value stage, so the copy has every effect the part has. A monster's
    E-rim controller adds its rim to the copy after the custom values (`shading/monster/e_rim.py`)."""
    from ..effects import effect_sources
    from ..shading import materials
    built, missing = [], {}
    swaps = {}
    coats = {}
    for item in ctx.character_states:
        if item.get("kind") == SWAP_KIND:
            swaps.setdefault((str(item["buff"]), item["controller"]), []).append(item)
        elif item.get("kind") == COAT_KIND:
            coats.setdefault((str(item["buff"]), item["controller"]), []).append(item)
    for items in coats.values():
        if finish_oilpaint_coat(ctx, items):
            built.append(str(items[0]["buff"]))
    for items in swaps.values():
        from . import hologram_state
        done = (hologram_state.finish_hologram_state if items[0]["row"].get("kind") == hologram_state.KIND
                else finish_controller_outline)(ctx, items)
        if done:
            built.append(str(items[0]["buff"]))
    from . import hologram_state
    hologram_state.apply_es(ctx)
    for item in ctx.character_states:
        if item.get("kind") == CHARACTER_KIND and item.get("buff") is not None \
                and finish_character_replacement(ctx, item):
            built.append(str(item["buff"]))
    for item in ctx.character_states:
        if item.get("kind") in (SWAP_KIND, COAT_KIND, CHARACTER_KIND):
            continue
        if item.get("outline") is not None:
            if finish_outline(ctx, item):
                built.append(str(item["buff"]))
            continue
        controller, target = item["controller"], item["target"]
        plain, obj = ctx.materials.get(target), ctx.parts.get(target)
        if plain is None or obj is None:
            continue
        leaf = effect_sources.leaf(controller)
        holder = item["properties"].get("CustomParam") or {}
        scalars, colors, skipped = parameters(holder, "Custom", PHASE)
        images = texture_parameters(holder, "Custom", PHASE)
        custom = bool(scalars or colors or images)
        rim, silence = False, False
        if item.get("rim"):
            rim, problem, skip, silence = rim_plan(ctx, item, plain, custom, leaf)
            if skip:
                continue
            if rim and problem is not None:
                from ..shading.monster import e_rim
                reason, script = problem[0], e_rim.UPDATE_HINTS[problem[1]]
                if custom:
                    row_engine.code(ctx, "warn", "controller_rim_not_built", "%s on %s: E rim not built: %s"
                                    % (leaf, target, script))
                    rim = False
                else:
                    row_engine.code(ctx, "warn", "controller_rim_refused", "%s on %s: %s; %s; this state is not "
                                    "built" % (leaf, target, reason, script))
                    continue
        name = "%s__%s" % (naming.strip_suffix(plain.name), leaf)
        material = own_copy(ctx, name)
        rim_text = ""
        if material is None:
            material = plain.copy()
            material.name = name
            material[RUN_PROPERTY] = ctx.state_copy_run
            material.use_fake_user = True       # unassigned until a state is chosen
            material[materials.SOURCE_PROPERTY] = plain.get(materials.SOURCE_PROPERTY, target)
            material[CONTROLLER_PROPERTY] = leaf
            for name in write_custom(ctx, material, scalars, colors, images):
                missing.setdefault((leaf, name), []).append(routing.part_of(target) or target)
            if rim:
                rim_text, removed = add_rim(ctx, material, item, obj, leaf, target, skipped, custom)
                if removed:
                    continue
            elif silence:
                from ..shading.monster import e_rim
                problem = e_rim.silence_nightmare(material)
                if problem is not None:
                    row_engine.code(ctx, problem[0], problem[1], "%s: %s" % (leaf, problem[2]))
        record(obj, item["buff"], material)
        built.append(str(item["buff"]))
        row_engine.code(ctx, "note", "controller_custom", "%s (%s phase): %s for %s: %s%s%s" % (
            leaf, PHASE, material.name, target,
            ", ".join(filter(None, [describe(scalars, colors), ", ".join(
                "%s %s" % (k, effect_sources.leaf(effect_sources.norm(v))) for k, v in images.items())])) or "nothing",
            rim_text, "; not applied: " + ", ".join(skipped) if skipped else ""))
    for (leaf, name), parts in sorted(missing.items()):
        row_engine.code(ctx, "warn", "controller_param_missing", "%s: no input for %s on %s; left as the part's own"
                        % (leaf, name, ", ".join(sorted(set(parts)))))
    from ..shading.monster import e_rim
    e_rim.release(ctx)
    own = getattr(ctx, "folder_states", None) or []
    if built and own:
        from . import buff_states
        buff_states.register_list(ctx, own)
    return sorted(set(built))


# ------------------------------------------------------------------------------ outline swaps
#
# A `ReplaceMaterial` controller whose replacement's master row carries `controller_outline` swaps the live part's
# outline shell, not a material slot: the part's own outline modifier takes a per-controller copy of the row's template
# and the row's input set, a store-only modifier after it carries the per-state values, and an Empty per model,
# parented to the root bone, anchors the pattern. The row says what each step uses; nothing here names a master.

SWAP_KIND = "controller_outline"        # the map row field, and the kind of the state items it gives
SWAP_COPY = "ww_ghostol_live"           # on a swap copy: Refresh Outlines writes its view constants
START = "Start"
# Unreal's curve key defaults, which the export leaves unwritten (FRichCurveKey).
INTERP = {"RCIM_Cubic": "cubic", "RCIM_Linear": "linear", "RCIM_Constant": "constant"}
KEY_DEFAULT_INTERP = "RCIM_Linear"
UNWEIGHTED = "RCTWM_WeightedNone"
COMPONENT = " A"                        # `<name> A`: the fourth component of the colour `<name>`
VIEW_INPUTS = ("HalfFOV", "ViewSizeX", "ViewSizeY")
SKELETAL_MESH = "SkeletalMesh"


def swap_row(material_json, kind=SWAP_KIND):
    """(master, the row's `controller_outline` block -- or the `kind` block, `controller_outline_coat` for the
    oil-paint coat) when the chain's master row is filled and has one, else (None, None)."""
    from ..effects import effect_sources
    master, row = routing.map_row(material_json)
    block = (row or {}).get(kind)
    if not isinstance(block, dict) or not effect_sources.filled((row or {}).get("status")):
        return None, None
    return master, block


def outline_swap_items(ctx, buff, controller, properties, parts, targets, kind=SWAP_KIND):
    """The state items of a controller whose replacement swaps the outline: one per outline copy (`ctx.outlines`) whose
    OL MI a targeted outline slot names, with the body sources whose objects take the state. Slots with no outline copy
    (the eye's `MI_Eye_OL`, never outlined here) are listed on the items as `unswapped`. `kind`: the row block that
    makes such a controller (`controller_outline`, or the oil-paint coat's `controller_outline_coat`), also the
    items' kind."""
    from . import controller_index
    from ..shading import outlines
    slots = controller_index.outline_slots(properties, parts, targets)
    if not slots:
        return []
    material_json = replacement_json(ctx, properties)
    master, row = swap_row(material_json, kind)
    if row is None:
        return []
    from ..shading import face_shadow
    # A split character's models each name the slot (Kmola's `OL_Hair` on `_Body` and on `_Hair2`): every model's MI
    # for it counts, not only the first model's.
    named = {}
    for model in face_shadow.model_paths(ctx):
        for slot, mi in mesh_parts(model).items():
            named.setdefault(slot, []).append(mi)
    found, unswapped = [], []
    for slot in slots:
        shells = [c for c in (getattr(ctx, "outlines", None) or {}).values()
                  if any(naming.same(c.get(outlines.SOURCE_PROPERTY, ""), mi) for mi in named.get(slot) or
                         [parts.get(slot, "")])]
        if not shells:
            unswapped.append(slot)
        for shell in shells:
            if any(item["outline"] == shell for item in found):
                continue
            bodies = [b for b in list(shell.get(outlines.FOR_PROPERTY) or []) if b in ctx.parts]
            if bodies:
                found.append({"kind": kind, "buff": buff, "controller": controller, "properties": properties,
                              "master": master, "row": row, "material_json": material_json, "slot": slot,
                              "outline": shell, "sources": bodies, "target": bodies[0], "rim": False})
    for item in found:
        item["unswapped"] = unswapped
    return found


# ---------------------------------------------------------------------- the state values (no bpy)

def rich_curve(keys, t):
    """Unreal's rich-curve value at `t` for unweighted keys (time, value, interp, arrive, leave): cubic, linear or
    constant segments, constant before the first key and after the last; a constant segment holds its first key."""
    if t <= keys[0][0]:
        return keys[0][1]
    if t >= keys[-1][0]:
        return keys[-1][1]
    for k0, k1 in zip(keys[:-1], keys[1:]):
        if k0[0] <= t <= k1[0]:
            if k0[2] == "constant":
                return k0[1]
            span = k1[0] - k0[0]
            a = (t - k0[0]) / span
            if k0[2] == "linear":
                return k0[1] + (k1[1] - k0[1]) * a
            p0, p3 = k0[1], k1[1]
            p1 = p0 + k0[4] * span / 3.0
            p2 = p3 - k1[3] * span / 3.0
            return ((1 - a) ** 3) * p0 + 3 * ((1 - a) ** 2) * a * p1 + 3 * (1 - a) * a * a * p2 + a ** 3 * p3
    return keys[-1][1]


def curve_keys(keys):
    """The export's keys as (time, value, interp, arrive, leave). Weighted tangents are not modelled (ValueError)."""
    found = []
    for key in keys or []:
        if key.get("TangentWeightMode", UNWEIGHTED) != UNWEIGHTED:
            raise ValueError("a curve with weighted tangents")
        found.append((float(key.get("Time", 0.0)), float(key.get("Value", 0.0)),
                      INTERP.get(key.get("InterpMode", KEY_DEFAULT_INTERP), "linear"),
                      float(key.get("ArriveTangent", 0.0)), float(key.get("LeaveTangent", 0.0))))
    return sorted(found, key=lambda k: k[0])


def phase_curve(entry, phase):
    """("float", keys) or ("color", [keys or None per channel]) of a parameter's phase curve, or None (a constant)."""
    curve = (entry.get("Group") or {}).get(phase + "Curve") or {}
    if not curve.get("bUseCurve"):
        return None
    data = curve.get("Curve") or {}
    if COLOR_CURVES in data:
        channels = [(data.get(COLOR_CURVES if i == 0 else "%s[%d]" % (COLOR_CURVES, i)) or {}).get("Keys") or []
                    for i in range(4)]
        return "color", [curve_keys(c) or None for c in channels]
    return "float", curve_keys((data.get("EditorCurveData") or {}).get("Keys"))


def value_at(entry, phase, t):
    """A parameter's value at time `t` (key units) of `phase`: its curve, else its constant; None when it has
    neither. A colour channel with no keys reads 0, as the game's curve evaluation does."""
    found = phase_curve(entry, phase)
    if found is None:
        constant = ((entry.get("Group") or {}).get(phase + "Curve") or {}).get("Constant")
        if isinstance(constant, dict):
            return tuple(float(constant.get(c, 0.0)) for c in "RGBA")
        return None if constant is None else float(constant)
    kind, data = found
    if kind == "float":
        return rich_curve(data, t) if data else None
    return tuple(0.0 if not channel else rich_curve(channel, t) for channel in data)


def key_times(entries, phase):
    """0 and every key time of the parameters' `phase` curves, each colour channel on its own, sorted."""
    times = {0.0}
    for entry in entries:
        found = phase_curve(entry, phase)
        if found is None:
            continue
        for keys in ([found[1]] if found[0] == "float" else [c for c in found[1] if c]):
            times.update(k[0] for k in keys)
    return sorted(times)


def swap_phase(properties, base, row, leaf=None):
    """(phase, key time or None, {parameter: value}) of a swap controller.

    The Loop values when they draw (opacity and width both above 0 over the MI's values; a row with no `opacity`
    parameter counts it 1); otherwise the row's `samples` time for the controller `leaf` when it lists one (Buling
    `_04`: the moment the game shows); otherwise the one Start sample with the largest opacity x width, over 0 and every
    Start key time, the earliest on a tie (two controllers have no hold phase: their Loop draws nothing). KeyError when
    the MI and the controller have no opacity or width."""
    param = properties.get("MaterialReplaceParam") or {}
    entries = [e for e in list(param.get("ReplaceMaterialFloatParameters") or [])
               + list(param.get("ReplaceMaterialColorParameters") or []) if e.get("Name")]
    opacity, width = row["phase"].get("opacity"), row["phase"]["width"]

    def at(phase, t):
        found = {}
        for entry in entries:
            value = value_at(entry, phase, t)
            if value is not None:
                found[entry["Name"]] = value
        return found

    def opacity_of(merged):
        return 1.0 if opacity is None else float(merged[opacity])

    loop = at(PHASE, 0.0)
    merged = dict(base, **loop)
    if opacity_of(merged) > 0.0 and float(merged[width]) > 0.0:
        return PHASE, None, loop
    samples = row.get("samples") or {}
    if leaf in samples:
        t = float(samples[leaf])
        return START, t, at(START, t)
    best = None
    for t in key_times(entries, START):
        sample = at(START, t)
        merged = dict(base, **sample)
        score = opacity_of(merged) * float(merged[width])
        if best is None or score > best[0]:
            best = (score, t, sample)
    return START, best[1], best[2]


def swap_state(properties, view, row, leaf=None):
    """(state, [parameters missing]) of a swap controller over its MI chain `view` (scalars, colors, textures; the
    master's defaults under the chain): the phase, the values per node of the copy (`<name> A` = a colour's fourth
    component; a row's node entry {input: parameter} maps names, a list keeps input = parameter), the row's constant
    node values, the switches (a body-hiding controller's `body_copy_switches` over them), the live modifier's values
    and textures, the outline inputs and the textures (as written, colour space; `auto`: the texture's own JSON, read
    when it is loaded). A parameter neither the chain nor the controller gives is left out and listed."""
    base = dict(view.scalars)
    base.update(view.colors)
    phase, t, chosen = swap_phase(properties, base, row, leaf)
    merged = dict(base, **chosen)
    missing = []

    def get(name):
        source = name[:-len(COMPONENT)] if name.endswith(COMPONENT) and name[:-len(COMPONENT)] in merged else name
        if source not in merged:
            missing.append(name)
            return None
        value = merged[source]
        if source != name:
            return float(value[3]) if isinstance(value, tuple) else None
        return [float(c) for c in value[:3]] if isinstance(value, tuple) else float(value)

    nodes = {}
    for node, names in row["nodes"].items():
        pairs = names.items() if isinstance(names, dict) else ((n, n) for n in names)
        nodes[node] = {i: v for i, v in ((i, get(p)) for i, p in pairs) if v is not None}
    constants = copy.deepcopy(row.get("node_constants") or {})
    switches = dict({n: False for n in row.get("ghost_off") or []}, **{n: True for n in row.get("ghost_on") or []})
    if body_hide(row, properties):
        switches.update(row.get("body_copy_switches") or {})
    live = {n: v for n, v in ((n, get(n)) for n in row["live_inputs"]["values"]) if v is not None}
    live_textures = {}
    for input_name, entry in (row["live_inputs"].get("textures") or {}).items():
        if view.textures.get(entry["parameter"]):
            live_textures[input_name] = (view.textures[entry["parameter"]], entry.get("srgb_input"))
        else:
            missing.append(entry["parameter"])
    outline_set = dict(row["outlines"]["values"])
    outline_set.update({n: v for n, v in ((n, get(n)) for n in row["outlines"]["from_state"]) if v is not None})
    textures = {}
    for node, (parameter, colorspace) in row["textures"].items():
        if view.textures.get(parameter):
            textures[node] = (view.textures[parameter], colorspace)
        else:
            missing.append(parameter)
    return {"phase": phase, "t": t, "nodes": nodes, "constants": constants, "switches": switches, "live": live,
            "live_textures": live_textures, "outlines": outline_set, "off": list(row["outlines"]["off"]),
            "textures": textures}, missing


AUTO_COLORSPACE = "auto"                # a row's texture colour space read from the texture's own JSON
BODY_HIDE = "hide"                      # a row's `body` entry: the filter's body slots go on `hide_material`


def body_hide(row, properties):
    """The row hides the body slots for the controller's filter (`body: {"BodyAndOutline": "hide"}`, Buling `_04`)."""
    body = row.get("body")
    kind = str(((properties or {}).get("Filter") or {}).get("SlotSpecifiedType") or "").rsplit("::", 1)[-1]
    return isinstance(body, dict) and body.get(kind) == BODY_HIDE


def texture_colorspace(path, colorspace, report=None):
    """The colour space a swap texture takes: the row's, or for `auto` the texture's own JSON (`textures.lookup`)."""
    if colorspace != AUTO_COLORSPACE:
        return colorspace
    from ..shading import textures
    return textures.colorspace_for(path, report)


# ---------------------------------------------------------------------- the build (finish)

def swap_groups(ctx, row, tag="ghostol", unbuilt="the outline swaps are not built"):
    """The row's groups and template in the file, appended from the effect compendium when missing (never replaced).
    False when they cannot be had (reported). An older group without one of the copy's `ghost_on` switches is used as
    it is, without that switch (reported). A template without one of the row's `template_nodes` (a `WW_GhostOL` v3 a
    Kamola ghost brought, where the Stylized row needs v4) is refused (reported). `tag` / `unbuilt`: the report codes'
    prefix and what is not built (the oil-paint coat's `oilpaint`)."""
    from ..core import multi
    from ..shading import effect_compendium
    done = getattr(ctx, "swap_groups", None)
    if done is None:
        done = ctx.swap_groups = {}
    key = (row.get("template"), row.get("live_group"))     # two rows share `WW_GhostOL`
    if key in done:
        return done[key]
    done[key] = False
    as_material = set(row.get("append_materials") or [])

    def present(name):
        return (bpy.data.materials if name in as_material else bpy.data.node_groups).get(name) is not None

    missing = [n for n in row.get("append") or [] if not present(n)]
    if missing:
        compendium = effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
        if compendium is None:
            row_engine.code(ctx, "warn", tag + "_groups_missing", "%s are not in the file and the effect compendium "
                            "was not found; %s" % (", ".join(missing), unbuilt))
            return False
        before_groups, before_materials = set(g.name for g in bpy.data.node_groups), set(m.name for m in bpy.data.materials)
        with bpy.data.libraries.load(str(compendium), link=False) as (source, target):
            absent = [n for n in missing if n not in (source.materials if n in as_material else source.node_groups)]
            if not absent:
                target.materials = [n for n in missing if n in as_material]
                target.node_groups = [n for n in missing if n not in as_material]
        if absent:
            row_engine.code(ctx, "warn", tag + "_groups_missing", "%s not in %s (%s); %s" % (
                ", ".join(absent), compendium.name, package.OLDER_COMPENDIUM, unbuilt))
            return False
        # Dependencies the file already had arrive as `.NNN`: folded onto the file's own.
        for collection, before in ((bpy.data.node_groups, before_groups), (bpy.data.materials, before_materials)):
            for block in list(collection):
                base = naming.strip_suffix(block.name)
                if block.name not in before and base != block.name and base in before and base not in missing:
                    block.user_remap(collection[base])
                    collection.remove(block)
        row_engine.code(ctx, "note", tag + "_groups_appended", "appended from %s: %s" % (compendium.name,
                                                                                        ", ".join(missing)))
    multi.keep([bpy.data.materials.get(n) for n in as_material])    # the template stays for the next character
    template = bpy.data.materials.get(row.get("template") or "")
    old = [n for n in row.get("template_nodes") or []
           if template is None or template.node_tree is None or template.node_tree.nodes.get(n) is None]
    if old:
        row_engine.code(ctx, "warn", "stylized_template_old", "%s in this file has no node %s (an older install, kept "
                        "since it was here first): remove it and its copies and import again; the outline "
                        "swaps are not built" % (row.get("template"), ", ".join(old)))
        return False
    for group_name, wanted in (row.get("requires") or {}).items():
        group = bpy.data.node_groups.get(group_name)
        have = set(by_input_name(group)) if group is not None else set()
        lacking = [n for n in wanted if n not in have]
        optional = [n for n in lacking if n in (row.get("ghost_on") or [])]
        if optional:
            row_engine.code(ctx, "warn", "ghostol_no_gate", "%s has no input %s (an older install): the outline swaps "
                            "are built without it (%s)" % (group_name, ", ".join(optional),
                                                          package.OLDER_COMPENDIUM))
        if [n for n in lacking if n not in optional] or (group is not None and group_name == row.get("live_group")
                                                          and not group.is_modifier):
            row_engine.code(ctx, "warn", tag + "_groups_missing", "%s lacks %s (%s); %s" % (
                group_name, ", ".join(lacking) or "the Modifier flag", package.OLDER_COMPENDIUM, unbuilt))
            return False
    done[key] = True
    return True


def by_input_name(group):
    from ..core import modifiers
    return modifiers.input_identifiers(group) if group is not None else {}


def put_input(node, name, value):
    """One unlinked input of a node: a colour takes rgb and alpha 1. True written, None linked, False absent."""
    socket = node.inputs.get(name)
    if socket is None:
        return False
    if socket.is_linked:
        return None
    current = socket.default_value
    if isinstance(value, (list, tuple)):
        value = tuple(value) + ((1.0,) if len(current) == 4 and len(value) == 3 else ())
    elif isinstance(current, bool):
        value = bool(value)
    socket.default_value = value
    return True


def swap_copy(ctx, row, state, leaf, mi):
    """The controller's copy of the row's template (`copy_name`), the state's values, the camera's view constants
    and the textures on it. (copy, [inputs not written])."""
    from ..core import camera_view
    from ..shading import outlines, textures
    template = bpy.data.materials.get(row["template"])
    name = row["copy_name"].format(character=ctx.character, controller=leaf)
    material = bpy.data.materials.get(name)
    if material is None:
        material = template.copy()
        material.name = name
    tree = material.node_tree
    unwritten = []
    for node_name, wanted in list(state["nodes"].items()) + list((state.get("constants") or {}).items()):
        node = tree.nodes.get(node_name)
        for input_name, value in wanted.items():
            if node is None or put_input(node, input_name, value) is False:
                unwritten.append(input_name)
    groups = [n for n in tree.nodes if n.type == "GROUP"]
    for input_name, value in state["switches"].items():
        # Every group with the switch (`UseStylized` sits on `Noise UV` and `Color UV`).
        written = [put_input(n, input_name, value) for n in groups if n.inputs.get(input_name) is not None]
        if not any(written):
            if input_name not in (row.get("ghost_on") or []):     # an older group without it: reported already
                unwritten.append(input_name)
    view = tree.nodes.get(row.get("view_node") or "")
    scene = getattr(ctx, "scene", None)
    if scene is None or scene.camera is None:
        row_engine.code(ctx, "warn", "controller_outline_view", "%s: no scene camera; %s keep the template's values "
                        "(Refresh Outlines writes them)" % (name, ", ".join(VIEW_INPUTS)))
    elif view is not None:
        width, height = outlines.view_size(scene)
        for input_name, value in zip(VIEW_INPUTS, (camera_view.half_fov(scene), width, height)):
            if value is not None:
                put_input(view, input_name, float(value))
    for node_name, (written, colorspace) in state["textures"].items():
        node = tree.nodes.get(node_name)
        path = json_read.resolve_texture(written, ctx.export_root)
        image = textures.load_image(path, ctx.report) if path is not None else None
        if node is None or image is None:
            row_engine.code(ctx, "warn", "controller_outline_texture", "%s: %s not loaded (%s); the template's image "
                            "stays" % (name, node_name, json_read.clean_texture_path(written)))
            continue
        textures.set_colorspace(image, texture_colorspace(path, colorspace, ctx.report))
        textures.set_alpha_mode(image, "CHANNEL_PACKED")
        node.image = image
    from ..shading import materials, outlines
    material[materials.SOURCE_PROPERTY] = mi
    material[CONTROLLER_PROPERTY] = leaf
    material[SWAP_COPY] = 1
    outlines.view_width_on(material, ctx.shader_blend)
    # The row's material settings (the hull's no-shadow switch works only when EEVEE runs the shader in the shadow
    # pass: transparent shadows on).
    for setting, value in (row.get("material_settings") or {}).items():
        setattr(material, setting, value)
    material.use_fake_user = True           # unassigned until a state is shown
    return material, unwritten


def model_info(model_path):
    """(stem, ImportedBounds origin in armature space (m), {MI leaves of its slots}) of one model, or None."""
    from mathutils import Vector
    for entry in json_read.load(Path(model_path).with_suffix(".json")) or []:
        if not isinstance(entry, dict) or entry.get("Type") != SKELETAL_MESH:
            continue
        origin = (entry.get("ImportedBounds") or (entry.get("Properties") or {}).get("ImportedBounds") or {}).get("Origin")
        if origin is None:
            return None
        return (Path(model_path).stem, Vector((origin["X"], -origin["Y"], origin["Z"])) / 100.0,
                set(mesh_parts(model_path).values()))
    return None


def rest_centre(armature, objects):
    """The bounding-box centre of the objects' raw meshes, in armature space, or None."""
    import numpy as np
    from mathutils import Vector
    points = []
    inverse = armature.matrix_world.inverted()
    for obj in objects:
        mesh = obj.data
        if not len(mesh.vertices):
            continue
        co = np.empty(len(mesh.vertices) * 3, np.float32)
        mesh.vertices.foreach_get("co", co)
        matrix = np.array(inverse @ obj.matrix_world)
        points.append(co.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3])
    if not points:
        return None
    every = np.vstack(points)
    return Vector(((every.min(0) + every.max(0)) / 2.0).tolist())


def root_bone(armature):
    return next((b for b in armature.data.bones if b.parent is None), None)


def own_empty(armature, name):
    """The Empty `name` (or a `.001` copy of it) of `armature`, else None. Character names are unique only per scene,
    so the same character in another scene has an Empty of the same name, parented to its own armature."""
    found = next((o for o in bpy.data.objects if o.type == "EMPTY" and o.parent == armature
                  and naming.strip_suffix(o.name) == name), None)
    if found is None:
        found = bpy.data.objects.get(name)
        found = found if found is not None and found.type == "EMPTY" and found.parent is None else None
    return found


def anchor_empty(ctx, armature, name, local):
    """The Empty `name`, parented to the root bone and placed at the armature-space point `local` as the bone carries
    it now (armature matrix x the root's pose offset x point). None without a root bone."""
    from mathutils import Matrix
    bone = root_bone(armature)
    if bone is None:
        return None
    empty = own_empty(armature, name)
    if empty is None:
        empty = bpy.data.objects.new(name, None)
        empty.empty_display_type = "PLAIN_AXES"
        empty.empty_display_size = 0.05
        # `<Char>_Main`, where the finishing sort puts the armature (found or made now, by the same rule). A related
        # model (a blueprint weapon or prop, `related.py`) has no finishing and no collections of its own: its anchor
        # stays beside its armature, never in a new `<model>_Main` under Characters.
        from ..importer import finish
        home = finish.main_collection(ctx) if getattr(ctx, "scene", None) is not None             and not getattr(ctx, "related", False) else None
        home = home or (armature.users_collection[0] if armature.users_collection else bpy.context.scene.collection)
        home.objects.link(empty)
    empty.parent = armature
    empty.parent_type = "BONE"
    empty.parent_bone = bone.name
    empty.matrix_parent_inverse = Matrix.Identity(4)
    bpy.context.view_layer.update()
    offset = armature.pose.bones[bone.name].matrix @ bone.matrix_local.inverted()
    target = armature.matrix_world @ offset @ local
    empty.matrix_world = Matrix.Translation(target)
    bpy.context.view_layer.update()
    return empty


def swap_anchors(ctx, row):
    """{outline copy name: its model's anchor Empty} for every outlined part of the import, made once per character
    and row. A part's model is the one whose slots hold its OL MI, else its body's MI, else the main model (reported).
    The anchor is the model's `ImportedBounds` origin, or the rest-pose bounding-box centre of its outlined parts when
    the two are further apart than the row's tolerance (reported)."""
    from ..importer import mesh_split
    from ..shading import face_shadow, outlines
    cache = getattr(ctx, "swap_anchors", None)
    if cache is None:
        cache = ctx.swap_anchors = {}
    key = row.get("anchor_suffix")
    if key in cache:
        return cache[key]
    found = cache[key] = {}
    armature = getattr(ctx, "armature", None)
    models = [m for m in (model_info(p) for p in face_shadow.model_paths(ctx)) if m is not None]
    if armature is None or not models:
        row_engine.code(ctx, "warn", "ghostol_anchor_missing", "no armature or no model bounds; the outline swaps' "
                        "anchors are not made (the pattern centres on the world origin)")
        return found
    owner, owned = {}, {}
    for shell in (getattr(ctx, "outlines", None) or {}).values():
        bodies = list(shell.get(outlines.FOR_PROPERTY) or [])
        source = shell.get(outlines.SOURCE_PROPERTY) or ""
        hit = [m for m in models if any(naming.same(source, mi) for mi in m[2])] or \
            [m for m in models if any(naming.same(b, mi) for b in bodies for mi in m[2])]
        if not hit:
            row_engine.code(ctx, "warn", "ghostol_anchor_model", "%s: no model lists %s; the main model's anchor is "
                            "used" % (shell.name, source))
            hit = [models[0]]
        owner[shell.name] = hit[0][0]
        objects = owned.setdefault(hit[0][0], [])
        for body in bodies:
            obj = mesh_split.object_for(ctx, body)
            if obj is not None and obj not in objects:
                objects.append(obj)
    empties = {}
    tolerance = float(row.get("anchor_tolerance_m", 0.0))
    for stem, origin, _mis in models:
        if stem not in owned:
            continue
        centre = rest_centre(armature, owned[stem])
        distance = (origin - centre).length if centre is not None else 0.0
        local = origin
        if centre is not None and distance > tolerance:
            row_engine.code(ctx, "warn", "ghostol_anchor_bbox", "%s: ImportedBounds origin %.3f m from the rest-pose "
                            "bounding-box centre (more than %.2f); the centre is used" % (stem, distance, tolerance))
            local = centre
        empty = anchor_empty(ctx, armature, "%s%s%s" % (ctx.character, key, stem), local)
        if empty is not None:
            empties[stem] = empty
    for copy_name, stem in owner.items():
        if stem in empties:
            found[copy_name] = empties[stem]
    return found


def finish_controller_outline(ctx, items):
    """One swap controller's state (`items`: its state items, one per outline copy, from `outline_swap_items`): the
    row's groups, the controller's copy of the row's template with the phase values, the anchors, and the state
    recorded on every part object the items reach -- the outline copy shown, the outline modifier's input set and the
    live modifier's values. True when it was built. Another kind of outline swap routes here by its own master row's
    `controller_outline` block."""
    from ..effects import effect_sources
    from ..importer import mesh_split
    first = items[0]
    row, properties, material_json = first["row"], first["properties"], first["material_json"]
    leaf = effect_sources.leaf(first["controller"])
    if not swap_groups(ctx, row):
        return False
    view = json_read.with_master_defaults(material_json)
    try:
        state, missing = swap_state(properties, view, row, leaf)
    except (KeyError, ValueError) as error:
        row_engine.code(ctx, "warn", "controller_outline_values", "%s: %s cannot be read (%s); not built" % (
            leaf, first["master"], error))
        return False
    copy, unwritten = swap_copy(ctx, row, state, leaf, material_json.material)
    anchors = swap_anchors(ctx, row)
    keep = list(row["outlines"].get("keep") or [])
    outline_inputs = {"keep": keep, "values": dict(state["outlines"], **{n: False for n in state["off"]})}
    anchor_input = row["live_inputs"]["anchor"]
    live_values = dict(state["live"], **swap_live_textures(ctx, state, leaf))
    reached = []
    for item in items:
        empty = anchors.get(item["outline"].name)
        live = {"modifier": row["live_modifier"], "group": row["live_group"],
                "inputs": dict(live_values, **{anchor_input: {"id": empty.name} if empty is not None else None})}
        if row.get("live_position"):
            live["position"] = row["live_position"]         # `before_outline`: a stage the outline reads
        for source in item["sources"]:
            obj = mesh_split.object_for(ctx, source)
            if obj is None or obj in reached:
                continue
            record(obj, item["buff"], None, outline=copy, outline_inputs=outline_inputs, live=live)
            reached.append(obj)
    if not reached:
        return False
    hidden = swap_hide(ctx, row, first, leaf)
    for name in sorted(set(missing + unwritten)):
        row_engine.code(ctx, "warn", "controller_param_missing", "%s: %s not given by the MI chain or the controller, "
                        "or no input on %s; the template's value stays" % (leaf, name, copy.name))
    if properties.get("bMaskOriginEffects"):
        row_engine.code(ctx, "note", "controller_mask_origin", "%s: bMaskOriginEffects is set; not built (its meaning "
                        "is not known)" % leaf)
    noted = getattr(ctx, "swap_noted", None)
    if noted is None:
        noted = ctx.swap_noted = set()
    if leaf in noted:
        return True                     # the same controller in another buff: reported once
    noted.add(leaf)
    unswapped = first.get("unswapped") or []
    if row.get("live_inputs", {}).get("textures"):
        note_stylized(ctx, row, state, leaf, copy, reached, hidden, unswapped)
        return True
    row_engine.code(ctx, "note", "controller_ghost_outline", "%s (%s%s): %s on %s; %s%s" % (
        leaf, state["phase"], "" if state["t"] is None else " t=%.4f" % state["t"], copy.name,
        ", ".join(sorted(o.name for o in reached)),
        ", ".join("%s %s" % (k, round(v, 4)) for k, v in [(n, state["outlines"][n]) for n in row["outlines"][
            "from_state"] if n in state["outlines"]] + list(state["live"].items())),
        "; not swapped: %s (no outline here)" % ", ".join(unswapped) if unswapped else ""))
    return True


def swap_live_textures(ctx, state, leaf):
    """{live input: {"id": image}, its sRGB switch: bool} for the state's live textures (the Stylized width texture):
    loaded, the texture's own colour space and Channel Packed; GN reads the bytes, so the switch converts sRGB in the
    graph. A texture that cannot be loaded is reported and left out (the live group's own image stays)."""
    from ..shading import textures
    found = {}
    for input_name, (written, srgb_input) in (state.get("live_textures") or {}).items():
        path = json_read.resolve_texture(written, ctx.export_root)
        image = textures.load_image(path, ctx.report) if path is not None else None
        if image is None:
            row_engine.code(ctx, "warn", "controller_outline_texture", "%s: %s not loaded (%s); the live modifier's "
                            "image stays" % (leaf, input_name, json_read.clean_texture_path(written)))
            continue
        space = texture_colorspace(path, AUTO_COLORSPACE, ctx.report)
        textures.set_colorspace(image, space)
        textures.set_alpha_mode(image, "CHANNEL_PACKED")
        found[input_name] = {"id": image.name}
        if srgb_input:
            found[srgb_input] = space == textures.SRGB
    return found


def swap_hide(ctx, row, first, leaf):
    """The body parts a body-hiding controller reaches (`hide` on its items, from `run`) record the row's
    `hide_material` as their state material: no offset, never `hidden` (that would hide the outline shell too). The
    parts' names, or [] (a missing material is reported)."""
    targets = first.get("hide") or []
    if not targets:
        return []
    material = bpy.data.materials.get(row.get("hide_material") or "")
    if material is None:
        row_engine.code(ctx, "warn", "controller_outline_hide", "%s: %s is not in the file; the body is not hidden"
                        % (leaf, row.get("hide_material")))
        return []
    hidden = []
    for target in targets:
        obj = ctx.parts.get(target)
        if obj is None or obj.name in hidden:
            continue
        record(obj, first["buff"], material)
        hidden.append(obj.name)
    return hidden


def note_stylized(ctx, row, state, leaf, copy, reached, hidden, unswapped):
    """The `M_Stylized_OL` swap's note."""
    outline, live = state["outlines"], state["live"]
    row_engine.code(ctx, "note", "controller_stylized_outline", "%s (%s%s): %s on %s; width %s, InnerOutlineOffset "
                    "%s, ws %s..%s; body hidden on %s%s" % (
                        leaf, state["phase"], "" if state["t"] is None else " t=%.4f" % state["t"], copy.name,
                        ", ".join(sorted(o.name for o in reached)), round(outline.get("OutlineClipWidth", 0.0), 4),
                        round(outline.get("InnerOutlineOffset", 0.0), 4), round(live.get("WidthScaleMin", 1.0), 4),
                        round(live.get("WidthScaleMax", 1.0), 4), ", ".join(sorted(hidden)) or "none",
                        "; not swapped: %s (no outline here)" % ", ".join(unswapped) if unswapped else ""))


# ------------------------------------------------------------------------------ the oil-paint coat
#
# A `ReplaceMaterial` controller whose replacement's master row carries `controller_outline_coat` (`M_OilPainting_CM`,
# LinNai's four `DA_Fx_Linnai_OilPainting*`) changes no material slot and no outline input: every outlined
# part it reaches shows a live modifier (`OilPaint Coat`, `GN_OilPaintCoat`) right after its outline, which drops the
# outline hull and adds a coat of the part with a per-controller copy of the row's template. The coat reads the
# part's `rest_position` (Blender's pre-armature positions), turned on by the state (`buff_states.follow_rest_position`).
# Values: the MI chain (master defaults under it) with the controller's Loop values over it, a curve held at its last
# key (`loop_hold`: the curves are not cyclic and the Loop span is unknown offline).

COAT_KIND = "controller_outline_coat"   # the map row field, and the kind of the state items it gives
COAT_TAG = "oilpaint"                   # its report codes
COAT_COPY = "ww_oilpaint"               # on a coat copy
LOOP_HOLD = "loop_hold"


def hold_phase(properties):
    """({parameter: Loop value}, held) of a coat controller: a curve read at its last key (a colour curve channel by
    channel, a channel with no keys 0), else the constant; `held` when a curve's last key differs from its first
    (a ramp: the `_P` pair)."""
    param = properties.get("MaterialReplaceParam") or {}
    found, held = {}, False
    for entry in list(param.get("ReplaceMaterialFloatParameters") or []) + list(
            param.get("ReplaceMaterialColorParameters") or []):
        if not entry.get("Name"):
            continue
        curve = phase_curve(entry, PHASE)
        times = []
        if curve is not None:
            for keys in ([curve[1]] if curve[0] == "float" else [c for c in curve[1] if c]):
                times.extend(k[0] for k in keys or [])
        value = value_at(entry, PHASE, max(times) if times else 0.0)
        if times and value is not None and value != value_at(entry, PHASE, min(times)):
            held = True
        if value is not None:
            found[entry["Name"]] = value
    return found, held


def coat_state(properties, view, row):
    """(state, [parameters missing]) of a coat controller over its MI chain `view` (scalars, colors, textures; the
    master's defaults under it): the values per node of the copy by input name (a `split_vectors` colour as xyz and
    `<name> A`, an `xyz_only` one as xyz, any other colour as rgb with alpha 1), the live modifier's values, the
    textures (as written, colour space; the row's `texture_defaults` for a parameter no MI sets), the row's
    `warn_unbuilt` parameters whose value differs, and whether a curve was held at its last key."""
    if row.get("phase", LOOP_HOLD) != LOOP_HOLD:
        raise ValueError("phase %s is not built" % row.get("phase"))
    base = dict(view.scalars)
    base.update(view.colors)
    loop, held = hold_phase(properties)
    merged = dict(base, **loop)
    split, xyz = set(row.get("split_vectors") or ()), set(row.get("xyz_only") or ())
    bounds_input = (row.get("bounds") or {}).get("input")
    missing = []

    def get(name):
        source = name[:-len(COMPONENT)] if name.endswith(COMPONENT) and name[:-len(COMPONENT)] in split else name
        if source not in merged:
            missing.append(name)
            return None
        value = merged[source]
        if source != name:
            return float(value[3]) if isinstance(value, tuple) else None
        if isinstance(value, tuple):
            rgb = [float(c) for c in value[:3]]
            return rgb if source in split or source in xyz else rgb + [1.0]
        return float(value)

    nodes = {}
    for node, names in row["nodes"].items():
        nodes[node] = {n: v for n, v in ((n, get(n)) for n in names if n != bounds_input) if v is not None}
    live = {n: v for n, v in ((n, get(n)) for n in row["live_inputs"].get("values") or []) if v is not None}
    textures = {}
    defaults = row.get("texture_defaults") or {}
    for node, (parameter, colorspace) in row["textures"].items():
        written = view.textures.get(parameter) or defaults.get(parameter)
        if written:
            textures[node] = (written, colorspace)
        else:
            missing.append(parameter)
    unbuilt = {n: merged[n] for n, built in (row.get("warn_unbuilt") or {}).items()
               if n in merged and not isinstance(merged[n], tuple) and abs(float(merged[n]) - float(built)) > 1e-9}
    return {"phase": PHASE, "held": held, "nodes": nodes, "live": live, "textures": textures,
            "unbuilt": unbuilt}, sorted(set(missing))


def model_diagonal(model_path):
    """2 x |ImportedBounds.BoxExtent| / 100 (m) of one model's JSON, or None."""
    for entry in json_read.load(Path(model_path).with_suffix(".json")) or []:
        if not isinstance(entry, dict) or entry.get("Type") != SKELETAL_MESH:
            continue
        extent = (entry.get("ImportedBounds") or (entry.get("Properties") or {}).get("ImportedBounds") or {}).get(
            "BoxExtent")
        if extent is None:
            return None
        return 2.0 * sum(float(extent.get(c, 0.0)) ** 2 for c in "XYZ") ** 0.5 / 100.0
    return None


def coat_bounds(ctx):
    """(Bounds Diagonal in m or None, the model it is from, [(other model, its differing value)]): the first of the
    import's models with an `ImportedBounds`."""
    from ..shading import face_shadow
    found = [(Path(p).stem, d) for p, d in ((p, model_diagonal(p)) for p in face_shadow.model_paths(ctx))
             if d is not None]
    if not found:
        return None, None, []
    return found[0][1], found[0][0], [(s, d) for s, d in found[1:] if abs(d - found[0][1]) > 1e-6]


def bounds_node_name(row):
    """The copy's node that has the row's bounds input, or None."""
    wanted = (row.get("bounds") or {}).get("input")
    return next((n for n, names in row["nodes"].items() if wanted in names), None)


def coat_copy(ctx, row, state, leaf, mi, diagonal):
    """The controller's copy of the row's template (`copy_name`), the state's values, the bounds input and the
    textures on it. (copy, [inputs not written], the bounds value an earlier import's copy keeps, else None)."""
    from ..shading import materials, textures
    template = bpy.data.materials.get(row["template"])
    name = row["copy_name"].format(character=ctx.character, controller=leaf)
    material = bpy.data.materials.get(name)
    fresh = material is None
    if fresh:
        material = template.copy()
        material.name = name
    tree = material.node_tree
    unwritten = []
    for node_name, wanted in state["nodes"].items():
        node = tree.nodes.get(node_name)
        for input_name, value in wanted.items():
            if node is None or put_input(node, input_name, value) is False:
                unwritten.append(input_name)
    bounds_input, kept = (row.get("bounds") or {}).get("input"), None
    node = tree.nodes.get(bounds_node_name(row) or "")
    if diagonal is not None and node is not None and node.inputs.get(bounds_input) is not None:
        current = float(node.inputs[bounds_input].default_value)
        if fresh or abs(current - diagonal) <= 1e-6:
            put_input(node, bounds_input, float(diagonal))
        else:
            kept = current      # a copy an earlier import of the character made: the first model's value stays
    for node_name, (written, colorspace) in state["textures"].items():
        node = tree.nodes.get(node_name)
        path = json_read.resolve_texture(written, ctx.export_root)
        image = textures.load_image(path, ctx.report) if path is not None else None
        if node is None or image is None:
            row_engine.code(ctx, "warn", COAT_TAG + "_texture", "%s: %s not loaded (%s); the template's image stays"
                            % (name, node_name, json_read.clean_texture_path(written)))
            continue
        textures.set_colorspace(image, texture_colorspace(path, colorspace, ctx.report))
        textures.set_alpha_mode(image, "CHANNEL_PACKED")
        node.image = image
    material[materials.SOURCE_PROPERTY] = mi
    material[CONTROLLER_PROPERTY] = leaf
    material[COAT_COPY] = 1
    material.use_fake_user = True           # unassigned: the live modifier shows it while a state is on
    return material, unwritten, kept


def finish_oilpaint_coat(ctx, items):
    """One coat controller's state (`items`: its state items, one per outline copy, from `outline_swap_items` with
    `COAT_KIND`): the row's groups, the controller's copy of the row's template, and the state recorded on every part
    object the items reach -- no material change, the live modifier after the outline with the copy, `rest_position`
    on. True when it was built."""
    from ..effects import effect_sources
    from ..importer import mesh_split
    first = items[0]
    row, properties, material_json = first["row"], first["properties"], first["material_json"]
    leaf = effect_sources.leaf(first["controller"])
    if not swap_groups(ctx, row, COAT_TAG, "the oil-paint coat is not built"):
        return False
    view = json_read.with_master_defaults(material_json)
    try:
        state, missing = coat_state(properties, view, row)
    except (KeyError, ValueError) as error:
        row_engine.code(ctx, "warn", COAT_TAG + "_values", "%s: %s cannot be read (%s); not built" % (
            leaf, first["master"], error))
        return False
    diagonal, model, others = coat_bounds(ctx)
    copy, unwritten, kept = coat_copy(ctx, row, state, leaf, material_json.material, diagonal)
    inputs = dict((row.get("live_inputs") or {}).get("fixed") or {}, **state["live"])
    inputs[row["live_inputs"]["material"]] = {"id": copy.name}
    live = {"modifier": row["live_modifier"], "group": row["live_group"], "after": row.get("live_after", "outline"),
            "inputs": inputs}
    if row.get("rest_position"):
        live["rest_position"] = True
    reached = []
    for item in items:
        for source in item["sources"]:
            obj = mesh_split.object_for(ctx, source)
            if obj is None or obj in reached:
                continue
            record(obj, item["buff"], None, live=live)
            reached.append(obj)
    if not reached:
        return False
    noted = getattr(ctx, "coat_noted", None)
    if noted is None:
        noted = ctx.coat_noted = set()
    if leaf in noted:
        return True                     # the same controller in another buff: reported once
    noted.add(leaf)
    for name in sorted(set(missing + unwritten)):
        row_engine.code(ctx, "warn", "controller_param_missing", "%s: %s not given by the MI chain or the controller, "
                        "or no input on %s; the template's value stays" % (leaf, name, copy.name))
    for name, value in sorted(state["unbuilt"].items()):
        row_engine.code(ctx, "warn", COAT_TAG + "_unbuilt", "%s: %s is %s; only %s is built (the path it drives is "
                        "not)" % (leaf, name, round(value, 6), row["warn_unbuilt"][name]))
    bounds_input = row["bounds"]["input"]
    node = copy.node_tree.nodes.get(bounds_node_name(row) or "")
    shown = float(node.inputs[bounds_input].default_value) if node is not None and node.inputs.get(bounds_input) \
        else None
    if diagonal is None:
        row_engine.code(ctx, "warn", COAT_TAG + "_no_bounds", "%s: no model JSON with ImportedBounds; %s keeps the "
                        "interface default %s" % (leaf, bounds_input, shown))
    elif kept is not None:
        row_engine.code(ctx, "note", COAT_TAG + "_bounds_shared", "%s: %s was made by another model's import; its "
                        "%s %.4f m stays (this model: %.4f m)" % (leaf, copy.name, bounds_input, kept, diagonal))
    if others:
        row_engine.code(ctx, "note", COAT_TAG + "_bounds_shared", "%s: %s from %s; %s differ" % (
            leaf, bounds_input, model, ", ".join("%s %.4f m" % o for o in others)))
    unswapped = first.get("unswapped") or []
    if unswapped:
        row_engine.code(ctx, "note", COAT_TAG + "_no_outline", "%s: %s reached but not outlined here; no coat on it"
                        % (leaf, ", ".join(unswapped)))
    values = {}
    for wanted in state["nodes"].values():
        values.update(wanted)
    clip, bias = values.get("ClipPos"), values.get("PositionBias")
    row_engine.code(ctx, "note", "controller_oilpaint", "%s (%s%s): %s on %s; ClipPos %s, PositionBias %s, %s %s m" % (
        leaf, state["phase"], ", held at last key" if state["held"] else "", copy.name,
        ", ".join(sorted(o.name for o in reached)), None if clip is None else round(clip, 4),
        None if bias is None else tuple(round(c, 4) for c in bias), bounds_input,
        None if shown is None else round(shown, 4)))
    return True
