"""The PartC weapon additions on top of the Second/Rim frames, for weapon and prop chains
(`MI_Char_WP`).

`second_rim` builds `NG_SecondEffect` and `NG_FresnelRim` as for Role: a switch counts only with
`UseEffectMaterial`, for weapons too (the 49 weapon materials without it name only the default
textures). This adds what PartC asks of a weapon:

* `NG_SecondEffect`: `UseUV1Weight` on, `UseCustomTime` on with `Time` from the material's
  Scene Time;
* its effect mask channel: with `UseVectorMaskChannel` on, the material's `EffectMaskChannel_Vector`
  (the game weighs the mask's channels with it, over the static channel); else the static channel;
  unset → A.

The noise is the group's own: `UseNoise`, `NoiseStrength` and `Second_NoiseStrength` from the
JSON, `R_Noise_A_Mask` through its closure (`second_rim`). `NoiseUV`, `Noise_UVSwitch` and
`Noise_UseScreenUV` are inputs of the group's `NoiseUV` panel.

A weapon controller that puts an effect MI into the outline slots (the `*004` family's drawn
controller, `DA_Fx_R5Gun004_Open`) is a Buff State (`drawn_shells`, `drawn_items`): the game draws
that MI over the weapon's own surface, translucent, in place of the outline. The state starts on
where `data/shown_at_import.json` lists it, so such a weapon is imported as it looks drawn.
"""

from pathlib import Path

from ..core import kinds, naming
from . import routing, second_rim

TIME_NODE = "GeometryNodeInputSceneTime"
TIME_OUT = "Seconds"
MASK_VECTOR = "EffectMaskChannel_Vector"
VECTOR_SWITCH = "UseVectorMaskChannel"

DRAWN_SUFFIX = "_Drawn"
DRAWN_PROPERTY = "ww_drawn_shell"       # on a drawn-shell object: the host object's name
# The replacement's master row blocks that build an outline-slot swap their own way (`states/controllers.py`).
OWN_OUTLINE_BLOCKS = ("controller_outline", "controller_outline_coat", "outline_slot")


def prepare(ctx):
    """Nothing to append: the noise is part of `NG_SecondEffect`."""
    ctx.weapon_fx_groups = {}
    return {}


def scene_time(material):
    return next((n for n in material.node_tree.nodes if n.bl_idname == TIME_NODE), None)


def set_mask(ctx, name, second, found):
    """The effect mask channel: with `UseVectorMaskChannel` on, the vector (RGB into the vector, A into
    `EffectMaskChannel A`, as weights); else the static channel `second_rim` wrote; unset → A."""
    vector = ctx.json[name].colors.get(MASK_VECTOR)
    if vector is not None and ctx.json[name].switches.get(VECTOR_SWITCH):
        second.inputs[second_rim.MASK_CHANNEL].default_value = tuple(float(v) for v in vector[:3])
        second.inputs[second_rim.MASK_CHANNEL + " A"].default_value = float(vector[3])
        return "vector"
    if (second_rim.SECOND in found
            and second_rim.MASK_CHANNEL not in found[second_rim.SECOND].masks):
        # A weapon's unset channel is A.
        second.inputs[second_rim.MASK_CHANNEL].default_value = (0.0, 0.0, 0.0)
        second.inputs[second_rim.MASK_CHANNEL + " A"].default_value = 1.0
    return None


def run(ctx):
    """The weapon additions on every weapon / prop material Second/Rim was built on."""
    done, by_vector = [], []
    for name, found in (getattr(ctx, "second_rim", None) or {}).items():
        material = ctx.materials.get(name)
        if material is None or kinds.rules_of(ctx.json[name]) != kinds.WP_RULES:
            continue
        nodes = second_rim.nodes_of(material)
        time = scene_time(material)
        second = nodes.get(second_rim.SECOND)
        if second is not None:
            for socket, value in (("UseUV1Weight", True), ("UseCustomTime", True)):
                if socket in second.inputs:
                    second.inputs[socket].default_value = value
            if time is not None and "Time" in second.inputs:
                material.node_tree.links.new(time.outputs[TIME_OUT], second.inputs["Time"])
            elif time is None:
                ctx.report.warn("effect", "%s has no Scene Time node for %s's Time"
                                          % (material.name, second_rim.SECOND))
            if second_rim.MASK_CHANNEL in second.inputs and set_mask(ctx, name, second, found):
                by_vector.append(name)
        done.append(name)
    if done:
        ctx.report.note("effect: weapon Second/Rim additions on %s"
                        % ", ".join(sorted(done)))
    if by_vector:
        ctx.report.note("effect: effect mask channel from %s (%s on) on %s"
                        % (MASK_VECTOR, VECTOR_SWITCH, ", ".join(sorted(by_vector))))
    return done


# ------------------------------------------------------------------------------ drawn weapons

def drawn_controllers(ctx):
    """[(controller package, properties, outline slots, replacement JSON)] -- the weapon's controllers
    (`controller_index.for_model`) that replace its outline slots' material with an MI on a built effect master
    whose row has no outline block of its own. Only on a weapon model."""
    from ..effects import effect_sources
    from ..states import controller_index, controllers
    model = getattr(ctx, "model_path", None)
    if not model or not getattr(ctx, "export_root", None) or kinds.kind_of(model) != kinds.WEAPON:
        return []
    slots = controllers.mesh_parts(model)
    found = []
    for path in controller_index.for_model(ctx.export_root, model):
        entry = controller_index.load(path)
        if entry is None or entry.get("Type") != controllers.CONTAINER:
            continue
        properties = entry["Properties"]
        if properties.get("MaterialApplyType") != controllers.REPLACE:
            continue
        chosen, _why = controller_index.target_slots(properties, slots, model=model)
        reached = controller_index.outline_slots(properties, slots, chosen)
        if not reached:
            continue
        material_json = controllers.replacement_json(ctx, properties)
        if material_json is None or material_json.raw is None:
            ctx.report.warn("effect", "%s: its replacement material is not in the export" % path.stem)
            continue
        if routing.effect_master(material_json) is None:
            continue
        _master, row = routing.map_row(material_json)
        if any(isinstance((row or {}).get(block), dict) for block in OWN_OUTLINE_BLOCKS):
            continue
        package = effect_sources.norm(path.relative_to(ctx.export_root).with_suffix("").as_posix())
        found.append((package, properties, reached, material_json))
    return found


def drawn_shells(ctx):
    """Stage 5, after the outline copies -- the objects of each drawn state (`drawn_controllers`). The controller
    replaces the outline slots' material with an effect MI; the game then draws that MI over the weapon's own surface
    (the same positions, front faces, translucent) and no outline. Each part whose outline copy outlines a reached slot
    gets a copy object (the same mesh data, Armature and parent) wearing a `WW_ES_Master` copy of that MI, registered as
    the MI's part and filled in stage 6 with the model's other effect copies, hidden until its state is shown
    (`drawn_items`). The part keeps its outline; the state hides it. The controller's fade-in is not played: the drawn
    values are the MI's own. Returns the objects made."""
    from ..importer import mesh_split
    from ..shading import heart, materials as materials_module, outlines, values
    from ..states import controllers
    ctx.drawn_shells = {}
    found = drawn_controllers(ctx)
    if not found:
        return []
    template = getattr(ctx, "refraction_template", None) or heart.append_material(
        ctx, routing.REFRACTION, "effect", "the drawn weapon's effect layer is not built")
    if template is None:
        return []
    ctx.refraction_template = template
    slots = controllers.mesh_parts(ctx.model_path)
    made = []
    for package, _properties, reached, material_json in found:
        leaf = material_json.material
        pairs = []
        for source, outline in list((getattr(ctx, "outlines", None) or {}).items()):
            if not any(naming.same(outline.get(outlines.SOURCE_PROPERTY, ""), slots.get(slot, "")) for slot in reached):
                continue
            host = mesh_split.object_for(ctx, source)
            if host is None or any(h == host for _s, h in pairs):
                continue
            material = ctx.materials.get(leaf)
            if material is None:
                material = template.copy()
                material.name = "WW_%s_%s" % (leaf, ctx.character)
                material[materials_module.TEMPLATE_IMAGES] = materials_module.template_images(material)
                material[values.TEMPLATE_VALUES] = values.template_values(material, routing.REFRACTION)
                material[materials_module.SOURCE_PROPERTY] = leaf
                ctx.json[leaf], ctx.materials[leaf] = material_json, material
            shell = host.copy()                     # shares the mesh data: the same surface as the host
            shell.name = "%s%s" % (host.name, DRAWN_SUFFIX)
            for collection in host.users_collection:
                collection.objects.link(shell)
            for slot_ref in shell.material_slots:
                slot_ref.link = "OBJECT"
                slot_ref.material = material
            shell[DRAWN_PROPERTY] = host.name
            shell[materials_module.EMPTY_PROPERTY] = True   # shown only while its state is (buff_states.apply)
            shell.hide_viewport = shell.hide_render = True
            pairs.append((shell, host))
            made.append(shell)
        if pairs:
            ctx.parts.setdefault(leaf, pairs[0][0])
            ctx.drawn_shells[package] = pairs
            ctx.report.note("effect: %s drawn as %s over %s in place of the outline, a state (%s)"
                            % (leaf, ", ".join(s.name for s, _h in pairs), ", ".join(h.name for _s, h in pairs),
                               package.rsplit("/", 1)[-1]))
        else:
            ctx.report.note("effect: %s acts on %s, which no outlined part of %s draws; not built"
                            % (package.rsplit("/", 1)[-1], ", ".join(reached), Path(str(ctx.model_path)).stem))
    return made


def drawn_items(ctx, buff, controller):
    """Stage 6, from `controllers.run` -- the state of a drawn controller whose objects `drawn_shells` made: each copy
    object shows its MI copy, and its part hides its outline. Returns the objects recorded."""
    from ..effects import effect_sources
    from ..states import controllers
    pairs = (getattr(ctx, "drawn_shells", None) or {}).get(effect_sources.norm(controller)) or []
    recorded = []
    for shell, host in pairs:
        material = shell.material_slots[0].material if shell.material_slots else None
        if material is None:
            continue
        controllers.record(shell, buff, material)
        controllers.record(host, buff, None, outline_off=True)
        recorded += [shell.name, host.name]
    return recorded
