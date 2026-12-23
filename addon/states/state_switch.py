"""State Switch -- swap a character between the looks it has in game.

A character whose appearance changes in play carries a numbered part per state:
TaiDaoNv has `Up01` and `Up02`, Aimisi has `Down01` and `Down02`. Both states are in the
export; only one is on the mesh. Switching re-reads the sibling JSON and writes its
textures and values into the material that is already in the slot.

**Only a material with numbered states switches.** The numbers are `01`, `02` on the part,
and an unnumbered part counts as state one when a `02` beside it exists (Jingran's `Eye` and
`Eye02`). Zanni's slot is `Up`, with `Up3` belonging to a different `.uemodel` entirely -- she
changes model, not material, and must be left alone, from either side: imported with `_Up3`,
her `Up3` does not go back to `Up`. Aimisi's `Face` has no other state and stays put while
her `Up01` moves.

**A state exists when it has a JSON and textures of its own**: Aimisi has an `Fx03.json`
with no `Fx03` texture anywhere, so she has two states, not three. Hearts, NPC
variants and the characters in the shipped state table (`state_table`) follow their own
rules, below and there.
"""

import re
from pathlib import Path

import bpy

from ..importer import finish
from ..core import json_read, paths, pipeline
from ..shading import materials, routing, textures, values

# The state on the end of a part, with the separator and the width it was written in:
# `Up01`, `Up1`, `Hair_2`.
STATE = re.compile(r"^(?P<base>.*?)(?P<separator>_?)(?P<number>\d+)$")


class Switchable:
    """One material that has somewhere else to go."""

    def __init__(self, material, source, states, current):
        self.material = material    # the Blender material in the slot
        self.source = source        # MI_R2T1TaidaonvMd10011Up01
        self.states = states        # every source name with textures, in state order
        self.current = current      # the index in `states` the material is showing

    @property
    def next_source(self):
        return self.states[(self.current + 1) % len(self.states)]

    def __repr__(self):
        return "<Switchable %s %d of %d>" % (self.source, self.current + 1, len(self.states))


def split_state(material_name):
    """`MI_...Up01` -> ("MI_...Up", "", "01"), or None when the part has no state."""
    part = routing.part_of(material_name)
    if not part:
        return None
    match = STATE.match(part)
    if match is None or not match.group("base"):
        return None
    head = material_name[:len(material_name) - len(part)]
    return (head + match.group("base"), match.group("separator"), match.group("number"))


def state_name(stem, separator, number, width):
    return "%s%s%0*d" % (stem, separator, width, number)


def has_textures(model_dir, source_name, exact=False):
    """A state is real when a texture is named after it.

    Named after it, not merely mentioned by it: `Fx03.json` exists for Aimisi and names
    other characters' textures, but the export has nothing called `T_...Fx03*`.

    `exact` is for an **unnumbered** state. `T_...Up01_D` starts with `T_...Up`, so the
    loose prefix would report a bare `Up` state for TaiDaoNv, who has only `Up01` and
    `Up02`. Requiring the underscore right after the name keeps the two apart.
    """
    prefix = "T_" + source_name[len(json_read.MATERIAL_PREFIX):] + ("_" if exact else "")
    for extension in textures.json_read.TEXTURE_EXTENSIONS:
        if any(model_dir.glob(prefix + "*" + extension)):
            return True
    return False


# An unnumbered part's later states are spelled `02`, `03`: no separator, two
# digits. Kmola's `Hair_2` and Zanni's `Up3` are deliberately not that shape, and stay out.
UNNUMBERED_WIDTH = 2


def state_exists(model_dir, source_name, exact=False):
    """A state is real when it has **both** a JSON and a texture of its own.

    Textures alone are not enough. Aimisi has a lone `T_...Hair01_FX` effects map with no
    `MI_...Hair01` beside it, and switching her `Hair` to a state with no JSON would put
    every value back to the template's default.

    A JSON alone is not enough either: her `Fx03.json` exists and names other characters'
    textures, but the export has nothing called `T_...Fx03*`.
    """
    return ((model_dir / (source_name + ".json")).is_file()
            and has_textures(model_dir, source_name, exact))


def states_for(material_name, model_dir):
    """Every state of a material (`state_exists`), in order, or [] when it has no other.

    **The first state need not carry a number.** Jingran wears `Eye`, `Bangs`, `Hair`
    and `Face` and has an `02` for each; nothing in the export ever spells those `Eye01`.
    So the bare stem is tried as state one, and the numbered spellings after it.
    """
    split = split_state(material_name)
    if split is not None:
        stem, separator, number = split
        width = len(number)
    elif routing.part_of(material_name):
        stem, separator, width = material_name, "", UNNUMBERED_WIDTH
    else:
        return []

    # The bare stem is state one only beside the shape an unnumbered state's later states
    # take: no separator, two digits. Zanni's `Up3` (her `_Up3` part, a different model),
    # Kmola's skin `Hair_2`, Luosela's `Hair2` are not that shape, so their bare `Up`/`Hair`
    # is not an earlier state of them. Otherwise one press would swap Zanni's `_Up3` meshes
    # to the other outfit's materials, and no press would bring them back.
    bare_counts = separator == "" and width == UNNUMBERED_WIDTH
    found = []
    if bare_counts and state_exists(model_dir, stem, exact=True):
        found.append(stem)
    for candidate in range(1, 10):
        name = state_name(stem, separator, candidate, width)
        if name not in found and state_exists(model_dir, name):
            found.append(name)
    return found if len(found) > 1 else []


def heart_states(material_name, model_dir):
    """Every state a Heart has a JSON for, in order.

    Its states share their textures -- Aimisi's `Fx03` draws with `Fx02`'s, AimisiGD's
    three horns with one `Corn_D` -- so the rule "a state has a texture named after it"
    finds too few: AimisiGD would not move at all. A Heart state is a sibling JSON. Which
    two of them the toggle uses is `pair_of`'s: AimisiGD `Corn01` <-> `Corn02` (the default); Aimisi's looks are
    her state-table row. [] for anything not a Heart.
    """
    from types import SimpleNamespace
    path = model_dir / (material_name + ".json")
    parsed, _chain, ok = json_read.read_chain(path, None) if path.is_file() else ({}, [], False)
    if not ok or not routing.is_heart(SimpleNamespace(textures=parsed["textures"],
                                                      scalars=parsed["scalars"])):
        return []
    split = split_state(material_name)
    if split is None:
        return []
    stem, separator, number = split
    found = [state_name(stem, separator, n, len(number)) for n in range(1, 10)]
    found = [name for name in found if (model_dir / (name + ".json")).is_file()]
    return found if len(found) > 1 else []


# An NPC part's material variants, beside the one its slot names:
# `MI_NH_FemaleM_133_02Hair` (a number before the part) or `MI_FemaleM_Face15_Seq` (a suffix).
VARIANT_SKIP = ("_OL", "_HET", "_HETA")


def npc_variants(source, folder, lent):
    """[The slot's material, then its variants with a JSON and a texture], or [] when
    `source` is not an NPC part or has no variant. Registers each variant's part.

    The materials a picked look names for this part (`lent.look_states`, from `npc_look`) are variants too, with or
    without a texture of their own: the look's list is the game's, not a guess from file names."""
    from ..core import kinds
    if kinds.kind_of(folder) != kinds.NPC:
        return []
    part = routing.part_of(source)
    base = next((name for slot, name in lent.slots.items()
                 if routing.slot_part(slot) == part), None) if part else None
    if base is None or not base.endswith(part):
        return []
    head = base[:-len(part)]
    numbered = re.compile(r"^%s\d+_?%s$" % (re.escape(head), re.escape(part)))
    found = []
    for path in sorted(Path(folder).glob(json_read.MATERIAL_PREFIX + "*.json")):
        name = path.stem
        if name == base or name.endswith(VARIANT_SKIP):
            continue
        if (numbered.match(name) or name.startswith(base + "_")) and state_exists(folder, name):
            found.append(name)
    for name, look_folder in (getattr(lent, "look_states", None) or {}).get(base, ()):
        if name != base and name not in found and (Path(look_folder) / (name + ".json")).is_file():
            found.append(name)
            lent.folders.setdefault(name, Path(look_folder))
    if not found:
        return []
    for name in found:
        routing.register_part(name, part)
        lent.folders.setdefault(name, Path(folder))     # read from its own folder
    return [base] + found


def with_variants(lent, model_dir, look_states=None):
    """Every NPC slot material's variants known to `lent` (folder and part); `look_states` the picked look's
    materials the armature keeps (`npc_look.states_of`)."""
    lent.look_states = look_states or {}
    for slot, name in list(lent.slots.items()):
        if routing.slot_part(slot):
            npc_variants(name, lent.dir_for(name, model_dir), lent)
    return lent


# Toggle State moves between **two** states. Some states a material ships are never worn in
# the game, and stepping through all of them is a nuisance: the pair is the first two found
# -- `01` and `02` -- unless a row below says otherwise. Rows are chosen by hand, by
# material; either state of a pair finds it.
STATE_PAIRS = ()


def pair_of(source, states):
    """The two states `source` toggles between, out of every state it has."""
    for pair in STATE_PAIRS:
        if source in pair and all(name in states for name in pair):
            return list(pair)
    return states[:2]


# ------------------------------------------------------------------------------ the set

def armature_of(obj):
    """The character's armature, from whatever the user happens to have selected."""
    if obj is None:
        return None
    if obj.type == "ARMATURE" and finish.MODEL_PROPERTY in obj:
        return obj
    if obj.parent is not None and obj.parent.type == "ARMATURE":
        return obj.parent if finish.MODEL_PROPERTY in obj.parent else None
    return None


def model_path_of(armature):
    return finish.model_of(armature) if armature else None


def parts_of(armature):
    """The other parts' .uemodels the character was built with."""
    return [paths.to_path(p) for p in (armature.get(finish.PARTS_PROPERTY, []) if armature
                                       else [])]


def materials_on(armature):
    """[(material, the source MI it was built from)] for this character, once each."""
    found = []
    seen = set()
    for obj in bpy.data.objects:
        if obj.type != "MESH" or obj.parent != armature:
            continue
        for slot in obj.material_slots:
            material = slot.material
            if material is None or material.name in seen:
                continue
            seen.add(material.name)
            source = material.get(materials.SOURCE_PROPERTY)
            if source:
                found.append((material, source))
    return found


def switchable(armature):
    """Every material on this character with somewhere to go (`toggle_pair`), as `Switchable`s."""
    model = model_path_of(armature)
    if model is None:
        return []
    model_dir = model.parent
    # A borrowed material's states are in the folder it came from, not this one;
    # an NPC's Face and Hair are in their own folders.
    from . import npc_look
    lent = with_variants(json_read.character_materials(model, parts_of(armature),
                                                       paths.find_export_root(model)),
                         model_dir, npc_look.states_of(armature))

    on_mesh = materials_on(armature)

    # A candidate state that is already worn is not an alternative to anything.
    # Shorekeeper carries `Up` and `Up02` in two slots at once: they are both on her at the
    # same time, so neither switches to the other.
    in_use = {source for _material, source in on_mesh}

    found = []
    for material, source in on_mesh:
        states = toggle_pair(source, model_dir, lent, in_use)
        if states:
            found.append(Switchable(material, source, states, states.index(source)))
    return found


def toggle_pair(source, model_dir, lent, in_use):
    """The two states Toggle State moves `source` between, or [] when it stays.

    Shared with the import, which has to know a material's other state before any toggle
    (Sparkle is built when either state of the pair asks for it).
    """
    folder = lent.dir_for(source, model_dir)
    variants = npc_variants(source, folder, lent)
    if variants:
        # An NPC part cycles through every variant, not a pair.
        variants = [name for name in variants if name == source or name not in in_use]
        return variants if len(variants) > 1 and source in variants else []
    states = heart_states(source, folder) or states_for(source, folder)
    states = [name for name in states if name == source or name not in in_use]
    states = pair_of(source, states)
    if len(states) < 2 or source not in states:
        return []
    return states


def other_states(source, model_dir, lent, in_use, export_root=None, model_path=None):
    """The materials `source` can be swapped to without a re-import: its Toggle State partner, then what the
    character's material controllers put on its part (Luosela's `Hair` -> `Hair2`). The import builds a switchable
    effect on `source` when any of them turns it on."""
    found = [name for name in toggle_pair(source, model_dir, lent, in_use) if name != source]
    if export_root is not None and model_path is not None:
        from . import controller_states
        table = controller_states.model_alternates(str(export_root), str(model_path))
        for name in table.get(controller_states.base_of(source), ()):
            if name != source and name not in found and name not in in_use:
                found.append(name)
    return found


# --------------------------------------------------------------------------- the switch

def outline_for(armature, source):
    """The outline copy of a body material: the copy that lists `source` among the body
    materials it outlines (its own `ww_source` is the OL MI). Two copies of one character share
    MI names, so the copy drawn by this armature's outline modifiers comes first, and a copy
    drawn by another character's outline is never returned."""
    from ..core import modifiers
    from ..shading import outlines

    def lists(material):
        return material is not None and source in list(material.get(outlines.FOR_PROPERTY) or ())

    others = set()
    if armature is not None:
        for obj in bpy.data.objects:
            if obj.type != "MESH" or obj.parent is None:
                continue
            for modifier in outlines.outline_modifiers(obj):
                ident = outlines.by_name(modifier.node_group).get("Outline Material")
                material = modifiers.get_input(modifier, ident) if ident else None
                if not lists(material):
                    continue
                if obj.parent == armature:
                    return material
                others.add(material.name)
    for material in bpy.data.materials:
        if lists(material) and material.name not in others:
            return material
    return None


def rename_only(material, old_source, new_source):
    """The state in the name, nothing else (an outline copy's `ww_source` is its OL MI)."""
    old_part = routing.part_of(old_source)
    new_part = routing.part_of(new_source)
    if old_part and new_part and old_part in material.name:
        material.name = material.name.replace(old_part, new_part, 1)


def rename(material, old_source, new_source):
    """Move the state in the material's name, leaving the rest of it alone."""
    old_part = routing.part_of(old_source)
    new_part = routing.part_of(new_source)
    if old_part and new_part and old_part in material.name:
        material.name = material.name.replace(old_part, new_part, 1)
    material[materials.SOURCE_PROPERTY] = new_source


def switch(armature, report=None):
    """Advance every switchable material one state. Returns ([(old source, new source)], report)."""
    from ..core.report import Report
    report = report if report is not None else Report()

    model = model_path_of(armature)
    if model is None:
        report.warn("setup", "this character has no %s, so its model folder is unknown; "
                             "it was set up before State Switch existed"
                             % finish.MODEL_PROPERTY)
        return [], report

    # With the option on, the images the switch stops using leave GPU memory.
    from ..shading import texture_limit
    scene = bpy.context.scene
    free = scene is not None and getattr(scene, texture_limit.FREE_PROPERTY, False)
    before = (texture_limit.images_in_use(m for m, _s in materials_on(armature))
              if free else set())

    moved = switch_states(armature, model, report)
    from ..shading import env_lights
    env_lights.reapply(armature)            # the environment-light toggle survives the switch
    if free:
        freed = texture_limit.release(before)
        report.note("state: %d texture(s) of the inactive state freed from GPU memory%s"
                    % (len(freed), (": " + ", ".join(freed)) if freed else ""))
    return moved, report


def switch_states(armature, model, report):
    """The switch itself: the shipped table's row, or the toggle pairs, then the FX states."""
    # A character in the shipped state table is switched by its row alone.
    from . import state_table
    if state_table.entry_for(armature) is not None:
        return state_table.switch(armature, report)

    # A companion effect with several states moves on every press too. Its
    # moves are reported, not returned: they are the effect's, not a material's.
    from ..shading import fx
    entries = switchable(armature)
    if not entries:
        fx.cycle(armature, report)
        return []

    moved = apply_moves(armature, model, {entry.next_source: entry for entry in entries},
                        report)
    fx.cycle(armature, report)
    # Jingran's dissolve on in his second state, off in his first.
    from ..shading import fire_dissolve
    fire_dissolve.on_switch(armature, moved, report)
    return moved


def apply_moves(armature, model, wanted, report, folders=None):
    """Move each material to a new source: {new source: entry with `.material` and
    `.source`}. `folders` = {new source: (its JSON's folder, the import source)} places a
    state's JSON outside the model folder (Qingxiao's `Seq`). Returns
    [(old source, new source)]."""
    # A context standing in for the run that made the character, with its armature and part
    # objects filled in; the rest of the run's context serves only steps this does not run.
    ctx = pipeline.new_context(model, model)
    ctx.report = report
    ctx.armature = armature
    # The character's part objects: every mesh parented to the armature.
    ctx.part_objects = [o for o in bpy.data.objects
                        if o.type == "MESH" and o.parent == armature]
    ctx.mesh = ctx.part_objects[0] if ctx.part_objects else None

    from . import npc_look
    ctx.model_materials = with_variants(
        json_read.character_materials(model, parts_of(armature), ctx.export_root),
        model.parent, npc_look.states_of(armature))
    slots = ctx.model_materials.slots
    for name, (folder, origin) in (folders or {}).items():
        ctx.model_materials.folders[name] = folder
        # A relocated state keeps its import's `_HET` (Qingxiao's `FaceSeq01` has none of
        # its own): an alias slot pair, so the reader's slot pairing reaches it.
        for slot, worn in list(slots.items()):
            if worn != origin or not slot.startswith(json_read.MAIN_SLOT):
                continue
            rest = slot[len(json_read.MAIN_SLOT):]
            slots["%s%s@%s" % (json_read.MAIN_SLOT, rest, name)] = name
            het = slots.get(json_read.HET_SLOT + rest)
            if het is not None:
                slots["%s%s@%s" % (json_read.HET_SLOT, rest, name)] = het

    # Read the **whole** character, with the moving materials swapped to their new state, so
    # the generations are decided as the run decided them. Every texture node is the
    # material's own, so only the movers' nodes change -- a moving Eye cannot reach the
    # Face's SDF, nor TaiDaoNv's Down02 her Up's matcap.
    replaced = {entry.source: new_source for new_source, entry in wanted.items()}
    ctx.json = {}
    for _material, source in materials_on(armature):
        name = replaced.get(source, source)
        ctx.json[name] = json_read.read_material(name, model.parent, ctx.export_root,
                                                 report, ctx.model_materials)
    from ..core import kinds
    ctx.generations = json_read.decide_generations(
        ctx.json, per_material=kinds.kind_of(model) != kinds.ROLE)
    ctx.materials = {name: entry.material for name, entry in wanted.items()}
    ctx.outlines = {name: outline_for(armature, entry.source)
                    for name, entry in wanted.items()}
    ctx.outlines = {name: outline for name, outline in ctx.outlines.items()
                    if outline is not None}

    refill(ctx, report)

    moved = []
    from ..shading import outlines
    for new_source, entry in wanted.items():
        outline = ctx.outlines.get(new_source)
        if outline is not None:
            # The outline follows the new state's own _OL.
            outlines.follow_state(ctx, entry.source, new_source, outline, armature)
            outline = ctx.outlines.get(new_source, outline)     # its own copy when the old one was shared
            rename_only(outline, entry.source, new_source)
        rename(entry.material, entry.source, new_source)
        moved.append((entry.source, new_source))
    # Groups the new state appended from the compendium bring the templates' packed images again.
    from ..shading import shader_assets
    shader_assets.complete(ctx)
    return moved


def refill(ctx, report):
    """Fill each material of `ctx.materials` ({new source: material}) from its new source's JSON: textures, values
    and the switchable effects (Sparkle, Second / Rim, MilkWay), over its template's own. `ctx.json` holds the whole
    character with the movers swapped to their new sources, `ctx.generations` decided from it. The outline is left
    alone. Shared by the switch and by the import's copies of a part for a controller's character material."""
    # A Heart goes back to its template first, so a key the new state does
    # not name takes the template's image or value, not the old state's.
    from ..shading import heart
    for material in ctx.materials.values():
        heart.reset(material)

    # The new state's textures were never loaded; the old state's stay, since the
    # other half of a two-state character is one press away.
    textures.run(ctx)

    # Texture placement again, for the materials that are moving.
    plan = routing.plan_for(ctx)
    for name, nodes in plan.local.items():
        material = ctx.materials.get(name)
        if material is None:
            continue
        for node_name, path in nodes.items():
            image = materials.image_at(ctx, path)
            if image is not None:
                materials.place_image(material, node_name, image)
        # A node the new state's JSON does not name shows the template's image, not the old
        # state's: TaiDaoNv's Down01 names no MatCapTex, her Down02 names premake12, and
        # without this Down01 would keep premake12 after the round trip. Then the TypeMask
        # placeholder rule, as the run applies it.
        template = plan.templates.get(name)
        for node_name in routing.LOCAL_NODES.get(template, ()):
            if node_name in nodes or materials.TEMPLATE_IMAGES not in material:
                continue
            node = material.node_tree.nodes.get(node_name)
            if node is not None and hasattr(node, "image"):
                node.image = materials.template_image(material, node_name)
        for cleared_name, node_name in plan.clear_local:
            node = material.node_tree.nodes.get(node_name) if cleared_name == name else None
            if node is not None and hasattr(node, "image"):
                node.image = None
        materials.matcaps_srgb(material)
        from ..shading.monster import hair_wpo
        hair_wpo.albedo(ctx, name, material, template)     # a UseWPOUV3 hair's albedo, on or off for the new state


    # A damaged character stays damaged. The damage comes off first, so the new
    # state's values land on the import's, and goes back on over them below.
    from ..shading import damage
    damaged = [material for material in ctx.materials.values() if damage.lift(material)]

    # Values and the switches that are not name matches, over the template's own:
    # a value the new state does not name goes back to the template, not the old state's.
    for name, material in ctx.materials.items():
        template = routing.template_for(name, ctx.generations.of(name), ctx.json.get(name))
        values.reset_to_template(material, template, report)
    values.run(ctx)

    # The Sparkle node was built for the pair; the new state turns it on or off.
    from ..shading import sparkle
    sparkle.toggle(ctx, report)
    from ..shading import char_hooks
    char_hooks.toggle(ctx, report)
    from ..shading import second_rim
    second_rim.toggle(ctx, report)
    from ..shading import milkway
    milkway.toggle(ctx, report)

    for material in damaged:
        damage.reapply(material)
    # The template reset turned a receiver's UseFaceShadowMesh off.
    from ..shading import face_shadow
    for material in ctx.materials.values():
        face_shadow.reapply(material)
