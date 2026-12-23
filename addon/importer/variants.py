"""Variants: the other blueprints that draw an imported model's body mesh with materials or attachments of their own.

Kernel Puppet's Anger, Worry, Reflection, Grief and Fright have no model of their own: each blueprint draws Joy's body
mesh with its own material overrides and its own weapon. Every blueprint whose body component (`CharacterMesh0`) draws
the imported mesh and sits under `Character/Monster/` or `Character/NPC/Monster/` is a candidate; a playable
character's model has none. What a pick would change: the body slots the candidate's overrides replace, and the mesh
or overrides of the components the default blueprint places (a component only the candidate lists has no place on the
body in the default's attachments file, so it does not count). A candidate that changes nothing folds into the
default; candidates that change the same things are one entry under the first with a game name.

Only entries with a game name are listed (the export's `WW_MonsterNames.json`, `blueprints`): the nameless ones are
quest, NPC and test copies of a named blueprint, and the report names them.

An entry is labelled by the parts it changes against the default: the body slots by slot name (`MI_SceneBody` and
`OL_Body` are "Body"), then the placed attachments by mesh part (`MO1JiBinMd00101Weapon01` is "Weapon"); a variant
that changes attachments only reads "Attachments: Weapon". The game name and the blueprints are the description. The
State list numbers the entries in its Look column.

The list is kept on the imported armature (`ww_variants`) with the entry shown (`ww_variant`, empty for the default).
"""

import json
import re
from pathlib import Path

from ..core import kinds
from . import bp_overrides

BODY = "CharacterMesh0"
LIST_PROPERTY, PICK_PROPERTY = "ww_variants", "ww_variant"
DEFAULT = ""
NPC_SUFFIX = "_npc"
DEFAULT_LABEL = "Default"
# The model code in front of a mesh's part: `MO1JiBinMd00101` in `MO1JiBinMd00101Weapon01`.
MESH_CODE = re.compile(r"^(?:SK_|SM_)?[A-Z]+\d[A-Za-z]*?M[dD]\d+_?")
MONSTER_FOLDERS = ("client/content/aki/character/monster/", "client/content/aki/character/npc/monster/")


def blueprint_names(export_root):
    """{blueprint package, lower case: [game names]} from the export's monster name table; {} without one."""
    data = kinds.read_json(Path(export_root) / kinds.NAME_TABLES["monster"]) or {}
    return data.get("blueprints") or {}


def drawn(export_root, blueprint):
    """{component, lower case: (mesh, overrides)} of a blueprint's mesh components other than the body."""
    found = {}
    for component, (mesh, overrides) in (bp_overrides.components(export_root, blueprint) if blueprint else {}).items():
        if not bp_overrides.same(component, BODY):
            found[component.lower()] = ((mesh or "").lower(), [(o or "").lower() for o in overrides])
    return found


def signature(model_path, export_root, blueprint, base=None):
    """What a blueprint draws, comparable between blueprints: the body's slots it replaces, and the mesh components
    of `base` (the default blueprint's) with the ones it lists itself in their place -- a component it does not list
    is placed as the default draws it, one the default does not have is not placed (`effect_sources.for_variant`)."""
    body = {}
    if blueprint:
        body, _missing = bp_overrides.by_index(model_path, export_root, (blueprint, BODY))
    base = base or {}
    others = dict(base)
    others.update({k: v for k, v in drawn(export_root, blueprint).items() if k in base})
    return json.dumps([sorted((i, p.lower()) for i, p in body.items()), sorted(others.items())])


def entries(model_path, export_root):
    """[(key, label, description)]: the default first (key ""), then each variant (key: its blueprint package).
    [] when the model has no variant."""
    return candidates(model_path, export_root)[0]


def candidates(model_path, export_root):
    """(entries as `entries`, [blueprints left out for having no game name])."""
    if export_root is None or model_path is None or kinds.kind_of(model_path) == kinds.ROLE:
        return [], []
    mesh = bp_overrides.package_of(model_path, export_root)
    if mesh is None:
        return [], []
    default, _component, _overrides, _note = bp_overrides.choose(model_path, export_root)
    parts = drawn(export_root, default)
    base = signature(model_path, export_root, default, parts)
    groups, seen = {}, set()
    for blueprint, component, _found in bp_overrides.draws(export_root, mesh):
        key = blueprint.lower()
        if not bp_overrides.same(component, BODY) or key in seen or (default and key == default.lower())                 or not key.startswith(MONSTER_FOLDERS):
            continue
        seen.add(key)
        groups.setdefault(signature(model_path, export_root, blueprint, parts), []).append(blueprint)
    folded = groups.pop(base, [])
    names = blueprint_names(export_root)

    def name_of(blueprint):
        found = names.get((blueprint or "").lower()) or []
        return found[0] if found else ""

    rows, nameless = [], []
    for blueprints in groups.values():
        ordered = sorted(blueprints, key=lambda b: (not name_of(b), b.lower().endswith(NPC_SUFFIX), b.lower()))
        if name_of(ordered[0]):
            rows.append((ordered[0], name_of(ordered[0]), ordered[1:]))
        else:
            nameless += ordered
    if not rows:
        return [], nameless
    rows.sort(key=lambda r: r[0].lower())
    default_name = name_of(default) if default else ""

    def describe(blueprint, name, also):
        text = "%s - %s" % (name, bp_overrides.leaf(blueprint)) if name else bp_overrides.leaf(blueprint)
        if also:
            text += "; %s draw%s the same" % (", ".join(bp_overrides.leaf(b) for b in also),
                                              "s" if len(also) == 1 else "")
        return text

    found = [(DEFAULT, DEFAULT_LABEL,
              "As imported: " + (describe(default, default_name, folded) if default else "no blueprint chosen"))]
    for blueprint, name, also in rows:
        found.append((blueprint, changes_label(model_path, export_root, blueprint, default), describe(blueprint, name, also)))
    return found, nameless


def slot_part(slot_name):
    """`Body` from `MI_Body`, `MI_SceneBody` or `OL_Body`; "" for an unnamed slot."""
    name = str(slot_name or "")
    for prefix in ("MI_", "OL_"):
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    if name.startswith("Scene") and len(name) > len("Scene"):
        name = name[len("Scene"):]
    return name


def mesh_part(mesh):
    """`Weapon` from `.../MO1JiBinMd00101Weapon01`: the mesh's name after the model code, without its number."""
    name = bp_overrides.leaf(mesh)
    rest = re.sub(r"[_\d]+$", "", MESH_CODE.sub("", name))
    return rest or name


def changes(model_path, export_root, blueprint, default):
    """([body parts], [attachment parts]) a blueprint changes against the default one, each part once, in slot and
    component order."""
    slots = bp_overrides.raw_slots(model_path)
    mine, _missing = bp_overrides.by_index(model_path, export_root, (blueprint, BODY), slots)
    theirs = bp_overrides.by_index(model_path, export_root, (default, BODY), slots)[0] if default else {}
    body = []
    for index, (slot_name, _material) in enumerate(slots):
        if (mine.get(index) or "").lower() != (theirs.get(index) or "").lower():
            part = slot_part(slot_name) or "slot %d" % index
            if part not in body:
                body.append(part)
    own = {k.lower(): v for k, v in bp_overrides.components(export_root, blueprint).items()}
    attached = []
    for component, (mesh, overrides) in (bp_overrides.components(export_root, default) if default else {}).items():
        if bp_overrides.same(component, BODY) or component.lower() not in own:
            continue
        new_mesh, new_overrides = own[component.lower()]
        if (new_mesh or "").lower() != (mesh or "").lower() or                 [(o or "").lower() for o in new_overrides] != [(o or "").lower() for o in overrides]:
            part = mesh_part(new_mesh or mesh) or component
            if part not in attached:
                attached.append(part)
    return body, attached


def changes_label(model_path, export_root, blueprint, default):
    """"Body + Weapon", "Body + Down + Weapon", "Attachments: Shield"."""
    body, attached = changes(model_path, export_root, blueprint, default)
    if body:
        return " + ".join(body + [p for p in attached if p not in body])
    if attached:
        return "Attachments: " + " + ".join(attached)
    return "Same parts"


def remember(ctx):
    """The variant list and the shown entry on the imported armature, when the model has variants."""
    armature = getattr(ctx, "armature", None)
    if armature is None or getattr(ctx, "related", False):
        return
    for key in (LIST_PROPERTY, PICK_PROPERTY):
        if key in armature:
            del armature[key]
    found, nameless = candidates(ctx.model_path, getattr(ctx, "export_root", None))
    if nameless:
        ctx.report.note("variant: not listed, no game name: %s" % ", ".join(bp_overrides.leaf(b) for b in nameless))
    if not found:
        return
    armature[LIST_PROPERTY] = json.dumps(found)
    armature[PICK_PROPERTY] = variant_of(ctx) or DEFAULT
    ctx.report.note("variant: %d variant(s) of this model's blueprint: %s" % (
        len(found) - 1, ", ".join(label for _key, label, _text in found[1:])))


def variant_of(ctx):
    """The variant blueprint the import draws, or None for the default."""
    blueprint = getattr(ctx, "blueprint_component", None)
    if blueprint and blueprint[0] and bp_overrides.same(blueprint[1] or "", BODY) and not getattr(ctx, "related", False):
        return blueprint[0]
    return None


def listed(armature):
    """[(key, label, description)] kept on the armature; [] when it has none."""
    try:
        return [tuple(e) for e in json.loads(armature.get(LIST_PROPERTY) or "[]")]
    except (TypeError, ValueError):
        return []


def shown(armature):
    return str(armature.get(PICK_PROPERTY, DEFAULT) or DEFAULT)


def label_of(armature):
    key = shown(armature)
    return next((label for k, label, _text in listed(armature) if k == key), key or "Default")
