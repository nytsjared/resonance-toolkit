"""Toggle Damage -- swap a character's textures for their damaged pair, and turn the
new-shading groups' own damage on.

The new-shading group `NG_Shader_Character_V2` draws the damage itself. The press sets
`UseDamage` on and `DamageIntensity` to 1.0 on every such node of the character, after keeping
what the import left there on the material; the next press puts that back. Both halves go the
same way on one press.

The damaged texture sits beside the ordinary one in the model folder, under the same name
with a marker before the suffix: `T_<stem>UpDamage_D` or `T_<stem>Up_Switch_D`. No material
JSON names it and nothing routes it, so the texture stage never loads it and only this tool ever does.

Availability is the whole rule. The old-shading characters carry five to seven of these and
the new-shading ones carry none at all, so nothing has to ask which generation a character
is -- a new-shading character simply finds nothing to swap. QianXia is the interesting
case: her body is old-generation and has `UpDamage` and `DownDamage`, and her `Bangs`, which
is new-generation, has a `Bangs_Switch` anyway. Going by what is on disk gets her right
without a rule about her.
"""

import bpy

from ..importer import finish
from ..core import json_read, naming, paths
from . import materials, textures
from ..states import state_switch

# The two spellings the export uses, tried in this order.
MARKERS = ("Damage", "_Switch")

# The groups that draw damage themselves, and what the press writes into them.
DAMAGE_GROUPS = ("NG_Shader_Character_V2",)
DAMAGE_ON = (("UseDamage", True), ("DamageIntensity", 1.0))
# On the material while it is damaged: {node name: {input: the value before the press}}.
AS_IMPORTED = "ww_damage_as_imported"
DAMAGED = "ww_damaged"              # on the armature: the last press made it damaged


def split_suffix(stem):
    """`T_..._Up_D` -> ("T_..._Up", "_D"). The suffix is the last underscored piece."""
    head, separator, tail = stem.rpartition("_")
    if not separator:
        return stem, ""
    return head, separator + tail


def damaged_names(stem):
    """Every damaged spelling of a texture stem."""
    base, suffix = split_suffix(stem)
    return [base + marker + suffix for marker in MARKERS]


def undamaged_name(stem):
    """The ordinary stem behind a damaged one, or None when it is not a damaged name."""
    base, suffix = split_suffix(stem)
    for marker in MARKERS:
        if base.endswith(marker):
            return base[:-len(marker)] + suffix
    return None


def find_file(folders, stem):
    """The texture file for a stem, in the first of `folders` that has it, or None."""
    for folder in folders:
        for extension in json_read.TEXTURE_EXTENSIONS:
            candidate = folder / (stem + extension)
            if candidate.is_file():
                return candidate
    return None


def counterpart(model_dir, image):
    """The other side of an image: its damaged pair, or its ordinary one.

    The image's own folder is searched first and the model's second. On a skin they are
    not the same folder: a skin's material may come from the base model, and its damaged
    pair is beside it there rather than beside the skin.

    Returns (path, to_damaged) or None when the image has no counterpart on disk.
    """
    if image is None or not image.filepath:
        return None
    here = paths.to_path(bpy.path.abspath(image.filepath))
    stem = here.stem
    folders = [here.parent] if here.parent != model_dir else []
    folders.append(model_dir)

    ordinary = undamaged_name(stem)
    if ordinary is not None:
        found = find_file(folders, ordinary)
        return (found, False) if found else None

    for candidate in damaged_names(stem):
        found = find_file(folders, candidate)
        if found:
            return (found, True)
    return None


# ------------------------------------------------------------------------------ the set

def texture_nodes(material):
    """Every image node at the material's top level. Shared groups are not touched."""
    if material is None or material.node_tree is None:
        return []
    return [n for n in material.node_tree.nodes if n.type == "TEX_IMAGE"]


def character_materials(armature):
    """Every material on this character, and its outline copy, once each."""
    found = []
    seen = set()
    for obj in bpy.data.objects:
        if obj.type != "MESH" or obj.parent != armature:
            continue
        for slot in obj.material_slots:
            if slot.material is None or slot.material.name in seen:
                continue
            seen.add(slot.material.name)
            found.append(slot.material)
            source = slot.material.get(materials.SOURCE_PROPERTY)
            outline = state_switch.outline_for(armature, source) if source else None
            if outline is not None and outline.name not in seen:
                seen.add(outline.name)
                found.append(outline)
    return found


def available(armature):
    """(node, material, path, to_damaged) for every node that has somewhere to go."""
    model = state_switch.model_path_of(armature)
    if model is None:
        return []
    model_dir = model.parent
    # A state-table row's damage map for the current state decides first.
    from ..states import state_table
    entry = state_table.entry_for(armature)

    found = []
    for material in character_materials(armature):
        for node in texture_nodes(material):
            other = state_table.NO_OPINION
            if entry is not None:
                other = state_table.damage_counterpart(armature, entry, model_dir, node.image)
            if other is state_table.NO_OPINION:
                other = counterpart(model_dir, node.image)
            if other is not None:
                found.append((node, material, other[0], other[1]))
    return found


def damage_nodes(armature):
    """(material, node) for every `DAMAGE_GROUPS` node at the top level of the character's
    materials. Outline copies have none, so they are passed over by the test itself."""
    found = []
    for material in character_materials(armature):
        if material.node_tree is None:
            continue
        for node in material.node_tree.nodes:
            if (node.type == "GROUP" and node.node_tree is not None
                    and naming.strip_suffix(node.node_tree.name) in DAMAGE_GROUPS):
                found.append((material, node))
    return found


def is_damaged(material):
    return bool(material.get(AS_IMPORTED))


def damage_on(material, nodes):
    """Keep the material's current values, then write `DAMAGE_ON`. Returns the inputs set."""
    kept = {}
    for node in nodes:
        values = {}
        for name, value in DAMAGE_ON:
            socket = node.inputs.get(name)
            if socket is None or socket.is_linked:
                continue
            values[name] = socket.default_value
            socket.default_value = value
        if values:
            kept[node.name] = values
    if kept:
        material[AS_IMPORTED] = kept
    return sum(len(v) for v in kept.values())


def damage_off(material):
    """Put back what `damage_on` kept. Returns the inputs set."""
    kept = material.get(AS_IMPORTED)
    count = 0
    for node_name, values in (kept or {}).items():
        node = material.node_tree.nodes.get(node_name)
        if node is None:
            continue
        for name, value in values.items():
            socket = node.inputs.get(name)
            if socket is not None and not socket.is_linked:
                socket.default_value = value
                count += 1
    if AS_IMPORTED in material:
        del material[AS_IMPORTED]
    return count


def lift(material):
    """While damaged, before Toggle State writes the new state's values: put the
    import's values back, so the switch writes onto them. True when there was damage to lift.

    Re-snapshotting after the switch instead would record the damage as imported: the JSONs
    never name `UseDamage`, so the switch leaves it on.
    """
    if not is_damaged(material):
        return False
    damage_off(material)
    return True


def reapply(material):
    """After the switch, damage a lifted material again over the new state's values
    (many JSONs write `DamageIntensity` 0.0, so the new state would hide it)."""
    nodes = [n for n in material.node_tree.nodes if n.type == "GROUP" and n.node_tree
             and naming.strip_suffix(n.node_tree.name) in DAMAGE_GROUPS]
    return damage_on(material, nodes)


def toggle_values(armature, to_damaged):
    """The new-shading half of the press. Returns the names of the materials that changed."""
    by_material = {}
    for material, node in damage_nodes(armature):
        by_material.setdefault(material.name, (material, []))[1].append(node)
    changed = []
    for name, (material, nodes) in by_material.items():
        if to_damaged and not is_damaged(material):
            if damage_on(material, nodes):
                changed.append(name)
        elif not to_damaged and is_damaged(material):
            if damage_off(material):
                changed.append(name)
    return changed


def toggle(armature, report=None):
    """One press: textures to their pair, new-shading groups' damage on or off.

    Returns (textures moved, report, names of the materials whose damage values changed).
    """
    from ..core.report import Report
    report = report if report is not None else Report()

    if state_switch.model_path_of(armature) is None:
        report.warn("setup", "this character has no %s, so its model folder is unknown; "
                             "it was set up before the tools existed"
                             % finish.MODEL_PROPERTY)
        return [], report, []

    entries = available(armature)
    nodes = damage_nodes(armature)
    if not entries and not nodes:
        return [], report, []

    # One direction for both halves. A damaged value snapshot means the character is
    # damaged. Otherwise the textures count: whichever direction has more to offer is the
    # one to go, so a character part-way through -- one node damaged, the rest not -- lands
    # wholly on one side rather than inverting piece by piece.
    if any(is_damaged(material) for material, _node in nodes):
        to_damaged = False
    elif entries:
        to_damaged = sum(1 for _n, _m, _p, damaged in entries if damaged) >= len(entries) / 2.0
    else:
        to_damaged = True

    switched = toggle_values(armature, to_damaged)
    if switched:
        report.note("damage %s on %d material(s): %s"
                    % ("on" if to_damaged else "off", len(switched), ", ".join(switched)))

    moved = []
    for node, material, path, damaged in entries:
        if damaged != to_damaged:
            continue
        image = textures.load_image(path, report)
        if image is None:
            continue
        # A damaged texture has its own texture JSON beside it, so the same colour-space rule applies.
        textures.apply_settings(image, path, report)
        was = node.image.name if node.image else None
        node.image = image
        moved.append((material.name, node.name, was, image.name))
    from . import env_lights
    env_lights.reapply(armature)
    if moved or switched:
        armature[DAMAGED] = to_damaged
        from . import see_through
        see_through.refresh(armature, report)     # the see-through copies follow the part's textures
    return moved, report, switched


def is_on(armature):
    """The character is damaged now: the direction of its last press (the panel's checkbox reads it)."""
    return bool(armature is not None and armature.get(DAMAGED))


_applies = {}       # (armature, model) -> the character has something to damage


def applies(armature):
    """The character has damaged textures or new-shading damage groups (cached: the textures are looked for on
    disk)."""
    model = state_switch.model_path_of(armature) if armature is not None else None
    if model is None:
        return False
    key = (armature.name, str(model))
    if key not in _applies:
        _applies[key] = bool(damage_nodes(armature) or available(armature))
    return _applies[key]
