"""Refresh Materials: every imported model in the file brought up to date with the shader .blend and the effect
compendium after either was edited, without setting the models up again.

The order:

1. Each model's shown state is taken off and remembered (environment lights, Nightmare Mode, Nightmare: Red, damage,
   the State list's look, buffs and parts, the Buff State, the mipmap level, outline visibility), and its hand edits
   are read: what each of its materials holds now against the record Run Setup left on it (`materials.hand_edits`).
   They are read before anything is replaced, so an edit on an input the new version no longer has is still seen.
2. The library: every template material and node group the addon brings from the two files is appended again and
   replaces the file's own in place (`user_remap`, then the old one's name), so every user -- every model and every
   placed effect -- gets the new version. A template's groups are paired with the file's by walking both trees node
   by node, so groups of the same name from the two files never mix. Groups and materials the user made are left
   alone.
3. Each model is built again beside itself from its recorded model files (`ww_model`, `ww_model_parts`) with
   Import Blueprint Meshes off: a temporary model in the same scene (`<Char>_2`). Its materials replace the model's
   own object by object and slot by slot, in the geometry-node inputs and in the buff states; replacing a material
   moves every reference to it (`user_remap`), and the new one takes the old one's name, so references by name stay
   good. A keyed node tree keeps its action. The temporary model goes through Remove Character.
4. The hand edits go back on by node and input name; one whose node or input is gone is reported. The rebuilt
   materials keep the record of the temporary model's run, so the edits are still edits next time. Then the shown
   state goes back on.

The rig, animation, face panel, placed effects (their groups aside), transforms and everything else on a model stay
as they were. Nothing aborts: a model that cannot be rebuilt is reported and left with its old materials.
"""

import json
import traceback
from types import SimpleNamespace

import bpy

from . import multi, naming, paths
from . import report as report_module

# The node trees a library group can be; compositor groups bring scenes and render layers with them and stay as
# they are.
TREE_TYPES = ("ShaderNodeTree", "GeometryNodeTree")
# The other kinds of data an append can drag in (a geometry group's Object Info, a template's images): folded onto
# the file's own of the same name.
OTHER_KINDS = ("objects", "meshes", "collections", "curves", "cameras", "lights", "texts", "actions", "worlds",
               "textures")
OLD_SUFFIX = "~refresh"


# ----------------------------------------------------------------------------- the models

def models():
    """([armatures of imported models], [armatures named by Run Setup with no recorded model])."""
    from ..effects import placer
    from ..importer import finish
    found, unknown = [], []
    for obj in bpy.data.objects:
        if obj.type != "ARMATURE" or obj.get(placer.PLACED):
            continue
        if finish.MODEL_PROPERTY in obj:
            found.append(obj)
        elif obj.get(multi.CHARACTER_PROPERTY):
            unknown.append(obj)
    return found, unknown


def name_of(armature):
    from . import remove_character
    return remove_character.character_of(armature) or armature.name


def model_objects(armature):
    """The model's own objects, as Remove Character finds them, without its placed effects and rig."""
    from . import remove_character
    from ..effects import placer
    from ..shading import see_through
    found = remove_character.survey(armature)
    return [o for o in found.objects if not o.get(placer.PLACED) and o is not found.rig and o is not found.metarig
            and not see_through.is_helper(o)]


def material_inputs(modifier):
    """[(identifier, material)] of a geometry-node modifier's material inputs."""
    from . import modifiers
    group = getattr(modifier, "node_group", None)
    if modifier.type != "NODES" or group is None:
        return []
    return [(item.identifier, modifiers.get_input(modifier, item.identifier)) for item in group.interface.items_tree
            if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT"
            and item.socket_type == "NodeSocketMaterial"]


def buff_states_of(obj):
    from ..states import controllers
    try:
        return json.loads(obj.get(controllers.STATES_PROPERTY, "{}"))
    except ValueError:
        return {}


def own_materials(objects):
    """The material copies the objects carry: slots, geometry-node inputs, buff states."""
    from . import remove_character
    found = []

    def add(material):
        if isinstance(material, bpy.types.Material) and material not in found and remove_character.is_copy(material):
            found.append(material)

    for obj in objects:
        for slot in getattr(obj, "material_slots", ()):
            add(slot.material)
        for modifier in getattr(obj, "modifiers", ()):
            for _key, material in material_inputs(modifier):
                add(material)
        for entry in buff_states_of(obj).values():
            add(bpy.data.materials.get((entry or {}).get("material") or ""))
            add(bpy.data.materials.get((entry or {}).get("outline") or ""))
    return found


# ----------------------------------------------------------------------------- the shown state

def outline_shown(armature):
    from . import modifiers
    return {(m.id_data.name, m.name): m.show_viewport for m in modifiers.outline_modifiers(armature)}


def is_damaged(armature):
    from ..shading import damage
    nodes = damage.damage_nodes(armature)
    if any(damage.is_damaged(material) for material, _node in nodes):
        return True
    return any(not to_damaged for _n, _m, _p, to_damaged in damage.available(armature))


def take_off(armature):
    """Take everything shown off the model, back to how Run Setup left it. Returns what to put back."""
    from ..shading import damage, env_lights, mipmaps
    from ..states import buff_states, state_list
    state = {"outlines": outline_shown(armature)}
    # The environment lights first: every later step puts them back on while the model's toggle is on.
    collection = env_lights.character_of(armature)
    state["env"] = env_lights.is_on(collection)
    if state["env"]:
        collection[env_lights.PROPERTY] = False
        env_lights.set_materials(collection, False)
    # The mode (Nightmare, Hologram) off before anything else, as every State-list change takes it off first.
    state["mode"] = state_list.mode_now(armature)
    if state["mode"] is not None:
        state_list.mode_off(armature, [])
    # Nightmare: Red off, so the rebuilt parts start from their own stacks; it goes back on last.
    from ..shading import nightmare_red
    state["red"] = nightmare_red.variant_of(armature)
    if state["red"] is not None:
        nightmare_red.switch_off(armature)
    state["damaged"] = is_damaged(armature)
    if state["damaged"]:
        damage.toggle(armature)
    state["pick"] = str(armature.get(state_list.PICK_PROPERTY, state_list.DEFAULT))
    state["buffs"] = state_list.active_buffs(armature)
    state["parts"] = state_list.switched_parts(armature)
    if state["pick"] != state_list.DEFAULT or state["buffs"] or state["parts"]:
        state_list.apply(armature, state_list.DEFAULT, keep_variant=True)
    state["buff"] = buff_states.current(armature)
    if state["buff"] != buff_states.NONE:
        buff_states.apply(armature, buff_states.NONE)
    state["mip"] = mipmaps.level_of(armature)
    if state["mip"] != mipmaps.OFF:
        mipmaps.apply(armature, mipmaps.OFF)
    return state


def put_back(armature, state, report):
    """The shown state again, in the order it is built up. What the State list could not build is in its own notes
    and report text, as after any pick."""
    from ..shading import damage, env_lights, mipmaps
    from ..states import buff_states, state_list
    if state["mip"] != mipmaps.OFF:
        mipmaps.apply(armature, state["mip"])
    lines = []
    if state["pick"] != state_list.DEFAULT:
        lines += state_list.apply(armature, state["pick"])
    for key in state["buffs"]:
        lines += state_list.apply(armature, key)
    for component in state["parts"]:
        lines += state_list.apply(armature, state_list.PART + state_list.SEPARATOR + component)
    if state["buff"] != buff_states.NONE and buff_states.current(armature) != state["buff"]:
        buff_states.apply(armature, state["buff"])
    if state["damaged"]:
        damage.toggle(armature)
    if state["mode"] is not None:
        state_list.mode_on(armature, state["mode"], lines)
    if state.get("red") is not None:
        from ..shading import nightmare_red
        nightmare_red.switch_on(armature, state["red"], lines)
    if state["env"]:
        collection = env_lights.character_of(armature)
        if collection is not None:
            collection[env_lights.PROPERTY] = True
            env_lights.set_materials(collection, True)
    from ..shading import face_look, scene_colors
    face_look.reapply(armature)
    from ..shading import wet
    wet.reapply(armature)
    scene_colors.wire_character(armature)
    from . import modifiers
    for modifier in modifiers.outline_modifiers(armature):
        shown = state["outlines"].get((modifier.id_data.name, modifier.name))
        if shown is not None:
            modifier.show_viewport = shown
            from ..shading import drop_weights
            drop_weights.follow(modifier)
    left = state_list.skipped(lines)
    if left:
        report.warn("material", "Refresh Materials: %s: %d thing(s) of its state were not built again (the State "
                                "list's report text has them)" % (name_of(armature), len(left)))


# ----------------------------------------------------------------------------- the library

def source_names(path):
    """(material names, node group names) a .blend holds; empty for a missing file."""
    if path is None or not paths.to_path(path).is_file():
        return set(), set()
    with bpy.data.libraries.load(str(path), link=False) as (source, _target):
        return set(source.materials), set(source.node_groups)


def is_template(material):
    from . import remove_character
    return not remove_character.is_copy(material)


def library_plan(shader, compendium, report):
    """{path: {"materials": {name: [file blocks]}, "node_groups": {...}}}: what each file replaces.

    The template scene's materials and the file's groups named exactly as a shader .blend group come from the
    shader .blend; what the addon appended (`ww_appended`) from the compendium when it holds the name, else from
    the shader .blend."""
    from ..importer import scene_setup
    shader_materials, shader_groups = source_names(shader)
    compendium_materials, compendium_groups = source_names(compendium)
    plan = {}

    def add(path, kind, name, block):
        plan.setdefault(str(path), {"materials": {}, "node_groups": {}})[kind].setdefault(name, []).append(block)

    for name in scene_setup.template_names():
        for material in [m for m in bpy.data.materials if naming.strip_suffix(m.name) == name and is_template(m)]:
            if name in shader_materials and not material.get(multi.APPENDED):
                add(shader, "materials", name, material)
    missing = []
    for material in [m for m in bpy.data.materials if m.get(multi.APPENDED) and is_template(m)]:
        name = naming.strip_suffix(material.name)
        source = compendium if name in compendium_materials else shader if name in shader_materials else None
        if source is None:
            missing.append(material.name)
        else:
            add(source, "materials", name, material)
    for group in [g for g in bpy.data.node_groups if g.bl_idname in TREE_TYPES and g.library is None]:
        name = naming.strip_suffix(group.name)
        if group.get(multi.APPENDED):
            source = compendium if name in compendium_groups else shader if name in shader_groups else None
            if source is None:
                missing.append(group.name)
            else:
                add(source, "node_groups", name, group)
        elif group.name in shader_groups:
            add(shader, "node_groups", group.name, group)
    if missing:
        report.warn("setup", "Refresh Materials: %s are in neither the shader .blend nor the compendium, so they "
                             "stay as they are" % ", ".join(sorted(missing)))
    return plan


def kinds_before():
    return {kind: set(getattr(bpy.data, kind)) for kind in ("materials", "node_groups", "images") + OTHER_KINDS}


def append(path, wanted):
    """Append the materials and groups `wanted` names from `path`. Returns ({(kind, name): the appended block},
    {kind: [every block that arrived]})."""
    before = kinds_before()
    material_names = sorted(wanted["materials"])
    group_names = sorted(wanted["node_groups"])
    with bpy.data.libraries.load(str(path), link=False) as (source, target):
        material_names = [n for n in material_names if n in source.materials]
        group_names = [n for n in group_names if n in source.node_groups]
        target.materials = list(material_names)
        target.node_groups = list(group_names)
    loaded = {}
    for name, block in zip(material_names, target.materials):
        if block is not None:
            loaded[("materials", name)] = block
    for name, block in zip(group_names, target.node_groups):
        if block is not None:
            loaded[("node_groups", name)] = block
    arrived = {kind: [b for b in getattr(bpy.data, kind) if b not in blocks] for kind, blocks in before.items()}
    return loaded, arrived


def tree_of(block):
    return block.node_tree if isinstance(block, bpy.types.Material) else block


class Pairs:
    """Old block -> the appended block that replaces it; an appended group a second old one also wanted is a
    duplicate, folded later when it is identical."""

    def __init__(self, arrived_groups):
        self.new = {}
        self.duplicates = []
        self.arrived = set(arrived_groups)

    def pair(self, old, new):
        if old is new or old is None or new is None:
            return
        known = self.new.get(old)
        if known is not None:
            if known is not new:
                self.duplicates.append((new, known))
            return
        self.new[old] = new
        self.walk(tree_of(old), tree_of(new))

    def walk(self, old_tree, new_tree):
        """The groups the two trees use, paired by the node that holds them, when the two take the same inputs: a
        node that now holds a different group (an outline group replaced by a newer one) must not hand the new group to the old
        one's other users, such as a monster body's own WPO modifier sharing it."""
        if old_tree is None or new_tree is None:
            return
        for node in old_tree.nodes:
            group = getattr(node, "node_tree", None) if node.type == "GROUP" else None
            twin = new_tree.nodes.get(node.name)
            other = getattr(twin, "node_tree", None) if twin is not None and twin.type == "GROUP" else None
            if group is not None and other is not None and other in self.arrived and \
                    multi.signature(group) == multi.signature(other):
                self.pair(group, other)


def fold_other(arrived, report):
    """Images and other data an append brought, folded onto the file's own: an image of the same name reading the same
    file (or packed alike), anything else of the same name and kind. Returns the count folded."""
    folded = 0
    for kind, blocks in arrived.items():
        if kind in ("materials", "node_groups"):
            continue
        collection = getattr(bpy.data, kind)
        blocks = [b for b in blocks if alive(b)]
        new = {b.as_pointer() for b in blocks}
        for block in blocks:
            name = naming.strip_suffix(block.name)
            old = next((b for b in collection if b.as_pointer() not in new and naming.strip_suffix(b.name) == name
                        and same_data(kind, b, block)), None)
            if old is None:
                continue
            block.user_remap(old)
            collection.remove(block)
            folded += 1
    return folded


def same_data(kind, old, new):
    if kind != "images":
        return True
    if (old.packed_file is None) != (new.packed_file is None):
        return False
    if old.packed_file is not None:
        return old.packed_file.size == new.packed_file.size and old.filepath == new.filepath
    return bpy.path.abspath(old.filepath).lower() == bpy.path.abspath(new.filepath).lower()


def remove_unused(arrived):
    """What arrived and nothing uses: dropped, repeated while one block held another."""
    removed = 0
    while True:
        free = [b for blocks in arrived.values() for b in blocks
                if alive(b) and b.users == 0 and not b.use_fake_user]
        if not free:
            return removed
        bpy.data.batch_remove(ids=free)
        removed += len(free)


def alive(block):
    try:
        return block.name is not None
    except ReferenceError:
        return False


def refresh_library(shader, compendium, report, export_root=None):
    """Every template material and node group from the two files appended again and put in place of the file's.
    Returns (materials replaced, groups replaced)."""
    plan = library_plan(shader, compendium, report)
    loads = []
    arrived_all = {}
    for path in (str(shader), str(compendium) if compendium is not None else None):
        wanted = plan.get(path) if path else None
        if not wanted:
            continue
        loaded, arrived = append(path, wanted)
        loads.append((wanted, loaded))
        for kind, blocks in arrived.items():
            arrived_all.setdefault(kind, []).extend(blocks)
    pairs = Pairs(arrived_all.get("node_groups", ()))
    for wanted, loaded in loads:
        for kind in ("materials", "node_groups"):
            for name, olds in wanted[kind].items():
                new = loaded.get((kind, name))
                if new is None:
                    report.warn("setup", "Refresh Materials: %s did not arrive; it stays as it was" % name)
                    continue
                for old in olds:
                    pairs.pair(old, new)
    # A group a template brings that no old tree pointed at: it replaces the file's group of that exact name when the
    # two take the same inputs.
    groups = arrived_all.get("node_groups", [])
    taken = set(pairs.new.values()) | {d for d, _k in pairs.duplicates}
    for group in groups:
        if group in taken:
            continue
        old = bpy.data.node_groups.get(naming.strip_suffix(group.name))
        if old is not None and old not in groups and old not in pairs.new and \
                multi.signature(old) == multi.signature(group):
            pairs.new[old] = group

    # Duplicates of one group from the two files: folded when identical, else each keeps its own users.
    kept = []
    for duplicate, known in pairs.duplicates:
        if not alive(duplicate) or duplicate is known:
            continue
        if multi.signature(duplicate) == multi.signature(known):
            duplicate.user_remap(known)
            bpy.data.node_groups.remove(duplicate)
        else:
            kept.append(duplicate.name)
    if kept:
        report.note("Refresh Materials: kept %s beside the same-named groups, because the two files' versions differ"
                    % ", ".join(sorted(kept)))

    names = {}
    for old, new in pairs.new.items():
        for key in old.keys():
            if key not in new.keys():
                new[key] = old[key]
        new.use_fake_user = old.use_fake_user
        names.setdefault(new, old.name)
        old.user_remap(new)
    replaced = {"materials": 0, "node_groups": 0}
    for old in list(pairs.new):
        kind = "materials" if isinstance(old, bpy.types.Material) else "node_groups"
        getattr(bpy.data, kind).remove(old)
        replaced[kind] += 1
    for new, name in names.items():
        new.name = name
    fold_other(arrived_all, report)
    if export_root is not None:
        from ..shading import shader_assets
        shader_assets.complete(SimpleNamespace(export_root=export_root, report=report))
        fold_other({"images": [i for i in arrived_all.get("images", ()) if alive(i)]}, report)
    remove_unused(arrived_all)
    return replaced["materials"], replaced["node_groups"]


# ----------------------------------------------------------------------------- one model

def counterpart_name(name, temporary, character):
    """The model's own object for one of the temporary model's: its name with the temporary name swapped back."""
    if name.startswith(temporary):
        return character + name[len(temporary):]
    return name.replace(temporary, character, 1) if temporary in name else None


def sources_of(obj):
    from ..shading import materials
    return tuple(s.material.get(materials.SOURCE_PROPERTY) if s.material else None
                 for s in getattr(obj, "material_slots", ()))


def match_objects(old_objects, new_objects, temporary, character):
    """[(old, new)] by name, the temporary name swapped back; a mesh renamed by the user by its slots' sources."""
    by_name = {o.name: o for o in old_objects}
    pairs, used = [], set()
    unmatched = []
    for new in new_objects:
        old = by_name.get(counterpart_name(new.name, temporary, character) or "")
        if old is not None and old.type == new.type and old not in used:
            pairs.append((old, new))
            used.add(old)
        else:
            unmatched.append(new)
    left = []
    for new in unmatched:
        key = sources_of(new)
        old = next((o for o in old_objects if o not in used and o.type == new.type == "MESH"
                    and any(key) and sources_of(o) == key), None)
        if old is None:
            left.append(new)
        else:
            pairs.append((old, new))
            used.add(old)
    return pairs, left


def material_pairs(object_pairs, report, character):
    """{old material: new material} from matched objects: slot by slot, geometry-node input by input, buff state by
    buff. Only the addon's copies are replaced; a material the user put in a slot stays."""
    from . import remove_character
    found = {}

    def add(old, new):
        if not (isinstance(old, bpy.types.Material) and isinstance(new, bpy.types.Material)) or old is new:
            return
        if not (remove_character.is_copy(old) and remove_character.is_copy(new)):
            return
        if old in found and found[old] is not new:
            report.note("Refresh Materials: %s: %s matches both %s and %s; %s is used"
                        % (character, old.name, found[old].name, new.name, found[old].name))
            return
        found[old] = new

    for old, new in object_pairs:
        old_slots, new_slots = list(old.material_slots), list(new.material_slots)
        if len(old_slots) != len(new_slots) and old.type == "MESH":
            report.warn("material", "Refresh Materials: %s has %d material slot(s), its rebuild %d; the first %d "
                                    "are matched" % (old.name, len(old_slots), len(new_slots),
                                                     min(len(old_slots), len(new_slots))))
        for old_slot, new_slot in zip(old_slots, new_slots):
            add(old_slot.material, new_slot.material)
        for modifier in new.modifiers:
            twin = old.modifiers.get(modifier.name)
            if twin is None or twin.type != modifier.type:
                continue
            olds = dict(material_inputs(twin))
            for key, material in material_inputs(modifier):
                add(olds.get(key), material)
        old_states = buff_states_of(old)
        for buff, entry in buff_states_of(new).items():
            for kind in ("material", "outline"):
                add(bpy.data.materials.get((old_states.get(buff) or {}).get(kind) or ""),
                    bpy.data.materials.get((entry or {}).get(kind) or ""))
    return found


def carry_animation(old, new, report):
    """A keyed material or node tree keeps its action on the rebuilt one; drivers are reported."""
    from ..animation import clip_states
    for source, target in ((old, new), (old.node_tree, new.node_tree)):
        data = getattr(source, "animation_data", None)
        if data is None or target is None:
            continue
        if data.action is not None:
            held = target.animation_data or target.animation_data_create()
            held.action = data.action
            try:
                held.action_slot = data.action_slot
            except (AttributeError, TypeError, RuntimeError):
                pass
        if len(data.drivers):
            report.warn("material", "Refresh Materials: %s has %d driver(s) on it, not carried to the rebuilt "
                                    "material" % (old.name, len(data.drivers)))
    for key in (clip_states.KEYS_PROPERTY, clip_states.FRAMES_PROPERTY):
        if key in old:
            new[key] = old[key]


def replace(old, new, report):
    """`new` takes `old`'s place everywhere and its name; `old` is removed, with the images only it showed."""
    from ..shading import materials
    carry_animation(old, new, report)
    images = [n.image for n in (old.node_tree.nodes if old.node_tree else ()) if n.type in materials.IMAGE_NODES
              and n.image is not None]
    name = old.name
    old.user_remap(new)
    old.name = name + OLD_SUFFIX
    new.name = name
    bpy.data.materials.remove(old)
    free = [i for i in set(images) if i.users == 0 and not i.use_fake_user]
    if free:
        bpy.data.batch_remove(ids=free)


def build_again(armature, shader, compendium, report, variant=None, attachments=False):
    """The temporary model: the model's recorded files built again with Run Setup. (context, None) or
    (None, why). `variant`: the variant blueprint to draw (`importer.variants`; "" the default), None for the one
    the model shows. `attachments`: the blueprint's attachments placed too."""
    from . import kinds, pipeline, prefs
    from ..importer import variants
    from ..states import state_switch
    model = state_switch.model_path_of(armature)
    if model is None or not model.is_file():
        return None, "its model %s is no longer in the export" % (model or "(none recorded)")
    parts = state_switch.parts_of(armature)
    gone = [str(p) for p in parts if p is None or not p.is_file()]
    if gone:
        return None, "its part(s) %s are no longer in the export" % ", ".join(gone)
    from ..importer import finish
    role = armature.get(finish.PARTS_ROLE_PROPERTY)
    joins = list(armature.get(finish.PARTS_JOINS_PROPERTY, []))
    if parts and len(joins) == len(parts):
        npc = None                      # each part by its own recorded join
    elif parts and role in (finish.SECOND_PART, finish.NPC_PARTS):
        npc = role == finish.NPC_PARTS
        if not npc and len(parts) > 1:  # several split parts of one model: every part, not only the first
            from .context import MODEL_PART
            npc, joins = None, [MODEL_PART] * len(parts)
    else:
        npc = kinds.kind_of(model) in (kinds.NPC, kinds.MONSTER) or len(parts) > 1
        if parts:
            report.note("Refresh Materials: %s does not record what its other parts were (set up before that was "
                        "kept), so they are imported as %s by its kind" % (name_of(armature), "an NPC's or a "
                                                                            "monster's parts" if npc else
                                                                            "its second part"))
    addon_prefs = prefs.get()
    ctx = pipeline.new_context(model, shader, export_root_override=getattr(addon_prefs, "export_root_override", None),
                               report=report_module.Report(), compendium_blend=compendium,
                               second_model=None if npc is not False or not parts else parts[0],
                               npc_parts=parts if npc else None,
                               parts=list(zip(parts, joins)) if npc is None else None)
    ctx.import_related = bool(attachments)
    ctx.place_cues = False
    ctx.see_through = False         # the copies of the model are rebuilt once, after the temporary model is gone
    # A picked NPC look keeps its name and starts in its own materials again.
    from ..states import npc_look
    ctx.look = armature.get(npc_look.LOOK_PROPERTY) or None
    variant = variants.shown(armature) if variant is None else variant
    if variant:
        ctx.blueprint_component = (variant, variants.BODY)
    try:
        pipeline.run(ctx, verbose=False)
    except pipeline.PreCheckFailed as failure:
        return None, "its pre-checks failed: %s" % failure
    except pipeline.SetupError as error:
        return ctx, "its setup stopped: %s" % error
    except Exception:
        drop_temporary(ctx, report)     # a crash in the build leaves no half-built temporary model behind
        raise
    if ctx.armature is None:
        return ctx, "the import brought no armature"
    return ctx, None


def drop_temporary(ctx, report):
    """The temporary model out of the file with Remove Character; its buff-state names cleared first, so the
    materials it handed over are not taken with it."""
    from . import remove_character
    from ..states import buff_states, controllers
    armature = getattr(ctx, "armature", None)
    if armature is None or not alive(armature):
        return
    for obj in [armature] + list(armature.children_recursive):
        for key in (controllers.STATES_PROPERTY, controllers.NONE_PROPERTY, controllers.NONE_MATERIAL,
                    buff_states.NONE_OUTLINE):
            if key in obj:
                del obj[key]
    remove_character.run(armature, report_module.Report())


def rebuild(armature, edits, shader, compendium, report, variant=None, attachments=None):
    """One model's materials replaced by a fresh build's, the hand edits put back. Returns the materials replaced,
    or None when the model could not be rebuilt. `variant`: as `build_again`. `attachments`: a function given the
    temporary model's context before it is removed, which then also places the blueprint's attachments."""
    from ..shading import materials
    character = name_of(armature)
    ctx, why = build_again(armature, shader, compendium, report, variant, attachments is not None)
    if why is not None:
        report.warn("setup", "Refresh Materials: %s was not rebuilt, %s; its materials stay as they were"
                    % (character, why))
        if ctx is not None:
            drop_temporary(ctx, report)
        return None
    try:
        temporary = ctx.character
        old_objects = model_objects(armature)
        new_objects = [o for o in model_objects(ctx.armature) if own_materials([o])]
        objects, left = match_objects(old_objects, new_objects, temporary, character)
        if left:
            report.warn("material", "Refresh Materials: %s: the rebuild has %s, which the model does not; not used"
                        % (character, ", ".join(sorted(o.name for o in left))))
        pairs = material_pairs(objects, report, character)
        before = own_materials(old_objects)
        unmatched = [m.name for m in before if m not in pairs]
        if unmatched:
            report.note("Refresh Materials: %s: %s have no counterpart in the rebuild and stay as they were"
                        % (character, ", ".join(sorted(unmatched))))
        moved = []
        for old, new in pairs.items():
            name = old.name
            found = edits.get(name)
            replace(old, new, report)
            moved.append(new)
            if found:
                for edit, why in materials.apply_edits(new, found):
                    report.warn("material", "Refresh Materials: %s: the hand edit on %s %s was not kept: %s"
                                % (new.name, edit["node"], describe(edit), why))
        if attachments is not None:
            attachments(ctx)
    finally:
        drop_temporary(ctx, report)     # the temporary model goes even when a step above fails
    from ..shading import see_through
    see_through.refresh(armature, report)     # the copies are made from the materials the model has now
    count = sum(len(v or ()) for k, v in edits.items() if bpy.data.materials.get(k) in moved)
    report.note("Refresh Materials: %s rebuilt: %d material(s) replaced, %d hand edit(s) carried over"
                % (character, len(moved), count))
    return moved


def describe(edit):
    kind = edit["kind"]
    if kind == "image":
        return "(its image %s)" % (edit.get("value") or "none")
    if kind in ("input", "output", "linked"):
        return "(%s %s)" % (kind if kind != "linked" else "input", edit.get("name"))
    return "(the node itself)"


# ----------------------------------------------------------------------------- the press

def read_edits(armature, report):
    """{material name: [hand edits]} for the model's materials with a record; the ones with none are reported."""
    from ..shading import materials
    edits, unrecorded = {}, []
    for material in own_materials(model_objects(armature)):
        found = materials.hand_edits(material)
        if found is None:
            unrecorded.append(material.name)
        elif found:
            edits[material.name] = found
    if unrecorded:
        report.warn("material", "Refresh Materials: %s: %d material(s) have no record of what was built (set up "
                                "before Refresh Materials existed), so their hand edits could not be kept; they are "
                                "rebuilt as Run Setup makes them: %s"
                    % (name_of(armature), len(unrecorded), ", ".join(sorted(unrecorded)[:12])
                       + (", ..." if len(unrecorded) > 12 else "")))
    return edits


def library_paths(shader_blend=None, compendium_blend=None):
    """The shader .blend and the compendium: the ones given, else the stored ones, the compendium beside the shader
    .blend when none is stored."""
    from . import prefs
    from ..shading import effect_compendium
    shader = paths.to_path(shader_blend) or prefs.shader_blend()
    compendium = effect_compendium.compendium_path(shader, compendium_blend or prefs.compendium_blend()) \
        if shader is not None else None
    return shader, compendium


def run(report=None, shader_blend=None, compendium_blend=None):
    """Refresh every imported model in the file. Returns (models rebuilt, [summary lines])."""
    from . import prefs, remove_character
    report = report if report is not None else report_module.Report()
    shader, compendium = library_paths(shader_blend, compendium_blend)
    if shader is None or not shader.is_file():
        report.warn("setup", "Refresh Materials: no shader .blend (%s); nothing was refreshed" % (shader or "unset"))
        return 0, ["no shader .blend"]
    if compendium is None:
        report.warn("setup", "Refresh Materials: no effect compendium beside %s; only the shader .blend's groups and "
                             "templates are refreshed" % shader.name)
    remove_character.object_mode()
    view_layer = bpy.context.view_layer
    active = view_layer.objects.active
    selected = [o for o in view_layer.objects if o.select_get()]

    found, unknown = models()
    for armature in unknown:
        report.warn("setup", "Refresh Materials: %s has no recorded model (set up before the model was kept on the "
                             "armature), so it is left as it was" % name_of(armature))
    shown, edits = {}, {}
    restored = set()
    try:
        for armature in found:
            shown[armature] = take_off(armature)
            edits[armature] = read_edits(armature, report)

        addon_prefs = prefs.get()
        override = getattr(addon_prefs, "export_root_override", None)
        from ..importer import finish
        root = next((paths.resolve_export_root(finish.model_of(a), override) for a in found),
                    None)
        materials_done, groups_done = refresh_library(shader, compendium, report, root)

        rebuilt = 0
        for armature in found:
            try:
                if rebuild(armature, edits[armature], shader, compendium, report) is not None:
                    rebuilt += 1
            except Exception as error:      # one model's failure leaves the others to be refreshed
                traceback.print_exc()
                report.warn("setup", "Refresh Materials: %s could not be rebuilt (%s: %s)"
                            % (name_of(armature), type(error).__name__, error))
            restored.add(armature)
            put_back(armature, shown[armature], report)
            from ..shading import see_through
            for copy in see_through.copies_of(armature):        # a part showing a state material hides its copy
                see_through.follow(copy.get(see_through.SOURCE))
    finally:
        for armature, state in shown.items():   # a failure above still gives every model its shown state back
            if armature not in restored and alive(armature):
                put_back(armature, state, report)

    for obj in selected:
        if alive(obj) and obj.name in view_layer.objects:
            obj.select_set(True)
    if active is not None and alive(active) and active.name in view_layer.objects:
        view_layer.objects.active = active
    lines = ["%d template material(s) and %d node group(s) replaced" % (materials_done, groups_done),
             "%d of %d model(s) rebuilt" % (rebuilt, len(found) + len(unknown))]
    if found:
        lines.append("placed effects: their groups are the new ones; their materials are not rebuilt")
    for line in lines:
        report.note("Refresh Materials: " + line)
    return rebuilt, lines
