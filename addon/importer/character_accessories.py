"""Character accessories: the items a character wears (Aemeath's Snowfluff Seal, Denia's doll, the Rover crowns),
from the export's `WW_CharacterAccessories.json`.

An accessory belongs to some skins of some characters (`owners`, each with the skin's model package). On its
character it is a model of its own, imported through the ordinary stages, then hung on the character the way the
game does it (`placement`):

* `socket`: its armature on the character's bone with the game's relative transform, in the game's bone frame
  (`attach.on_bone`; the owner's `transform_index` picks the transform where a skin has its own), its idle animation
  on it when the game plays one;
* `leader_pose`: skinned to the character's skeleton, so its bones copy the character's bones of the same name
  (`attach.follow`), at the character's origin.

The Rover rows have two models (`variants`), the owner's `variant` picks the one its skin wears. Removing the
character removes its accessories (`remove_character.run` asks `on_character`). As in the game, an accessory takes the
place of a worn one of the same `group`, and of the part built into the character's mesh that
`data/worn_accessories.json` names for it (Mornye's own head ring, the bear on Denia's hip): a Mask modifier hides the
part, and removing the accessory shows it again (`show_part`). Run Setup puts on the accessories a
character's skin wears by default (`put_on_defaults`: the owner's `default_worn`, Denia's black bear, Suisui's own
hairpin).
"""

import json
from pathlib import Path

from ..core import kinds
from . import attach

FILE = "Client/Content/Aki/WW_CharacterAccessories.json"
OWNER = "ww_character_accessory"          # on an accessory's armature: its accessory id
ROVER = "Rover"
REPLACED = Path(__file__).resolve().parents[1] / "data" / "worn_accessories.json"
PART_MASK = "WW Replaced Part"            # the vertex group and the Mask modifier that hide a replaced part


def rows(root):
    """The accessories of the export's table, [] when it has none."""
    data = kinds.read_json(Path(root) / FILE) if root is not None else None
    found = data.get("accessories") if isinstance(data, dict) else None
    return list(found or [])


def accessory(root, accessory_id):
    return next((r for r in rows(root) if r.get("id") == accessory_id), None)


def label(row):
    return row.get("name_en") or row.get("name") or str(row.get("id"))


def owner_name(row):
    """Whose it is, as one name: the character, "Rover" for the Rover rows, or the names joined."""
    names = list(dict.fromkeys(ROVER if c.startswith(ROVER) else c for c in row.get("characters") or []))
    return ", ".join(names)


def package_file(root, package, extension):
    if root is None or not package:
        return None
    path = Path(root) / (package + extension)
    return path if path.is_file() else None


def model_package(root, armature):
    """The package of the model an imported armature was set up from (lower case), or ""."""
    from . import catalog, finish
    path = armature.get(finish.MODEL_PROPERTY) if armature is not None else None
    found = catalog.package(root, path) if path else None
    return (found or "").lower()


def owner_of(row, root, armature):
    """The `owners` entry of `row` whose skin model `armature` was set up from (its split parts count), or None."""
    model = model_package(root, armature)
    if not model:
        return None
    for owner in row.get("owners") or []:
        package = str(owner.get("model") or "").lower()
        if package and (model == package or model.startswith(package + "_")):
            return owner
    return None


def variant_of(row, owner=None):
    variants = row.get("variants") or [{}]
    index = (owner or {}).get("variant") or 0
    return variants[index] if 0 <= index < len(variants) else variants[0]


def on_character(armature):
    """The armatures of every accessory hung on `armature`."""
    import bpy
    return [o for o in bpy.data.objects if o.type == "ARMATURE" and o.get(OWNER) and o.parent == armature]


def hang(character, accessory_armature, row, owner, root, report):
    """Hang an imported accessory on its character as the game does. True when placed."""
    variant = variant_of(row, owner)
    placement = variant.get("placement") or {}
    accessory_armature[OWNER] = int(row.get("id") or 0)
    if placement.get("mode") == "leader_pose":
        return attach.follow(character, accessory_armature, label(row), report) > 0
    transforms = placement.get("transforms") or [{}]
    index = (owner or {}).get("transform_index") or 0
    transform = transforms[index] if 0 <= index < len(transforms) else transforms[0]
    placed = attach.on_bone(character, accessory_armature, placement.get("socket"), transform, label(row), report)
    if variant.get("idle_anim"):
        attach.idle(accessory_armature, package_file(root, variant["idle_anim"], ".ueanim"), label(row), report)
    return placed


def replaced_bone(accessory_id):
    """The bone holding the character's own part the accessory takes the place of, or None."""
    try:
        data = json.loads(REPLACED.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return next((r.get("bone") for r in data.get("rows") or [] if r.get("accessory") == accessory_id), None)


def part_points(character, obj, bone_name):
    """The vertices of `obj` held by the character's bone `bone_name` or one below it."""
    bone = character.data.bones.get(bone_name)
    if bone is None:
        return []
    below = {bone.name} | {b.name for b in bone.children_recursive}
    bones = {g.index for g in obj.vertex_groups if g.name in character.data.bones}
    held = {g.index for g in obj.vertex_groups if g.name in below}
    found = []
    for vertex in obj.data.vertices if held else ():
        weights = [(g.weight, g.group) for g in vertex.groups if g.group in bones]
        if weights and max(weights)[1] in held:
            found.append(vertex.index)
    return found


def own_meshes(character):
    """The character's own mesh parts: not an accessory's, a weapon's or an effect's."""
    return [o for o in character.children if o.type == "MESH" and o.vertex_groups
            and any(m.type == "ARMATURE" and m.object == character for m in o.modifiers)]


def hide_part(character, accessory_id):
    """Hide the character's own part the accessory takes the place of. Returns the number of points hidden."""
    bone = replaced_bone(accessory_id)
    count = 0
    for obj in own_meshes(character) if bone else ():
        points = part_points(character, obj, bone)
        if not points:
            continue
        group = obj.vertex_groups.get(PART_MASK) or obj.vertex_groups.new(name=PART_MASK)
        group.add(points, 1.0, "REPLACE")
        mask = obj.modifiers.get(PART_MASK) or obj.modifiers.new(PART_MASK, "MASK")
        mask.vertex_group, mask.invert_vertex_group = group.name, True
        mask.show_expanded = False
        obj.modifiers.move(obj.modifiers.find(mask.name), 0)        # first, so the outline goes with the part
        count += len(points)
    return count


def show_part(character, accessory_id):
    """Show the part `hide_part` hid for the accessory again (it is being removed)."""
    if character is None or not replaced_bone(accessory_id):
        return
    for obj in own_meshes(character):
        mask, group = obj.modifiers.get(PART_MASK), obj.vertex_groups.get(PART_MASK)
        if mask is not None:
            obj.modifiers.remove(mask)
        if group is not None:
            obj.vertex_groups.remove(group)


def take_off_group(character, row, root, report):
    """Remove the worn accessories the game would swap out for `row`: those of its group."""
    group = row.get("group") or 0
    if not group:
        return
    from ..core import remove_character
    same = {int(r.get("id") or 0) for r in rows(root) if r.get("group") == group}
    for worn in on_character(character):
        if worn.get(OWNER) in same:
            remove_character.run(worn, report)


def put_on(character, row, root, new_context, report, on_stage=None):
    """Import accessory `row` and hang it on `character` (an imported armature of one of its owners). `new_context(mesh
    path)` makes the import's context. Returns (ok, message)."""
    from ..core import steps
    return steps.run_stages(put_on_steps(character, row, root, new_context, report), on_stage)


def put_on_steps(character, row, root, new_context, report):
    """`put_on` as a job (`core/steps.py`): yields the import's (index, count, label) stages."""
    owner = owner_of(row, root, character)
    if owner is None:
        return False, "%s is not %s's accessory" % (label(row), character.name)
    mesh = package_file(root, variant_of(row, owner).get("mesh"), ".uemodel")
    if mesh is None:
        return False, "%s's mesh is not in the export" % label(row)
    from ..core import pipeline
    take_off_group(character, row, root, report)
    ctx = new_context(mesh)
    yield from pipeline.run_steps(ctx, verbose=False)
    for category, message in ctx.report.warnings:
        report.warn(category, message)
    armature = getattr(ctx, "armature", None)
    if armature is None:
        return False, "%s imported no armature" % label(row)
    hang(character, armature, row, owner, root, report)
    hidden = hide_part(character, int(row.get("id") or 0))
    if hidden:
        report.note("setup: %s takes the place of the character's own part (%d points hidden)" % (label(row), hidden))
    return True, "%s put on %s" % (label(row), character.name)


def worn_by_default(root, armature):
    """The accessories the skin `armature` was set up from wears by default."""
    found = []
    for row in rows(root):
        owner = owner_of(row, root, armature)
        if owner is not None and owner.get("default_worn"):
            found.append(row)
    return found


def put_on_defaults(character, root, new_context, report, progress=None):
    """Put on `character` the accessories its skin wears by default, unless already on. Returns their names.
    `progress` (the button's progress line, or None) names each one's import."""
    from ..core import steps
    return steps.run_through(put_on_defaults_steps(character, root, new_context, report), progress)


def put_on_defaults_steps(character, root, new_context, report):
    """`put_on_defaults` as a job (`core/steps.py`): yields a progress label per stage of each import."""
    from ..core import steps
    worn = {o.get(OWNER) for o in on_character(character)}
    done = []
    for row in worn_by_default(root, character):
        if int(row.get("id") or 0) in worn:
            continue
        try:                # one accessory that fails leaves the character and the other accessories as they are
            ok, message = yield from steps.stages(put_on_steps(character, row, root, new_context, report),
                                                  "putting on %s" % label(row))
        except Exception as error:
            ok, message = False, "%s could not be put on (%s: %s)" % (label(row), type(error).__name__, error)
        if ok:
            done.append(label(row))
        else:
            report.warn("setup", message)
    return done
