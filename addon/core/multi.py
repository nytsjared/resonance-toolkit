"""More than one character in one scene.

What lives here is what several stages share: the character's name and its uniqueness, the
templates kept for the next character, groups reused instead of appended again, and the head
empties each character gets of its own.
"""

import re
from pathlib import Path

import bpy

from . import naming

CHARACTER_PROPERTY = "ww_character"   # on the imported armature: the character's own name
APPENDED = "ww_appended"              # on a group or material the addon appended
SUFFIX = re.compile(r"^(?P<base>.+)_(?P<n>\d+)$")


# ------------------------------------------------------------------------------ names

def characters_in(scene):
    """The character names already set up in `scene` (their armatures carry the name)."""
    names = set()
    for obj in scene.objects:
        if obj.type == "ARMATURE" and obj.get(CHARACTER_PROPERTY):
            names.add(obj[CHARACTER_PROPERTY])
    return names


def unique_name(character, scene):
    """The second Zanni in a scene is `Zanni_2`, the third `Zanni_3`. A name nobody has yet is returned
    as it is."""
    taken = characters_in(scene) | {c.name for c in scene.collection.children_recursive}
    if character not in taken:
        return character
    number = 2
    while "%s_%d" % (character, number) in taken:
        number += 1
    return "%s_%d" % (character, number)


def character_of(armature):
    """The character an imported armature belongs to, as Run Setup named it; None when the
    armature carries no name (the caller falls back to the mesh-name parse)."""
    if armature is None:
        return None
    return armature.get(CHARACTER_PROPERTY) or None


def armature_of(character):
    """The imported armature of `character`, or None."""
    for obj in bpy.data.objects:
        if obj.type == "ARMATURE" and obj.get(CHARACTER_PROPERTY) == character:
            return obj
    return None


# ------------------------------------------------------------------------------ templates

def keep(datablocks):
    """A fake user, so the end-of-run purge leaves the template for the next character."""
    for block in datablocks:
        if block is not None and not block.use_fake_user:
            block.use_fake_user = True


# ------------------------------------------------------------------------------ reused groups

def signature(group):
    """What has to match for two groups to be the same: every interface
    socket's name, type, direction and identifier, in order."""
    return tuple((item.in_out, item.name, item.socket_type, item.identifier)
                 for item in group.interface.items_tree
                 if getattr(item, "item_type", "") == "SOCKET")


def tagged(collection, name):
    """The datablock named `name` (suffix stripped) the addon appended before, or None."""
    for block in collection:
        if naming.strip_suffix(block.name) == name and block.get(APPENDED):
            return block
    return None


def append_groups(path, wanted, report=None, category="effect"):
    """The node groups `wanted` from `path`, reusing what the file already has.

    1. A group the addon appended before (tagged) is used as it is; nothing is appended.
    2. The rest are appended. One that arrives beside an identical group already in the file
       (same name, same interface) is folded onto it -- an untagged copy from an earlier
       addon version, or the shader `.blend`'s own copy -- and that one is used and tagged.
    3. Helpers the append brought are folded onto identical copies; a helper
       whose same-named copy differs is kept and reported.

    Returns {name: group} for everything found; a name that is nowhere is left out.
    """
    found = {}
    missing = []
    for name in wanted:
        group = tagged(bpy.data.node_groups, name)
        if group is not None:
            found[name] = group
        else:
            missing.append(name)
    if not missing:
        return found

    before = list(bpy.data.node_groups)
    with bpy.data.libraries.load(str(path), link=False) as (source, target):
        target.node_groups = [name for name in missing if name in source.node_groups]
    arrived = [g for g in bpy.data.node_groups if g not in before]

    def same_in_file(group):
        return next((g for g in before if naming.strip_suffix(g.name)
                     == naming.strip_suffix(group.name)
                     and signature(g) == signature(group)), None)

    for name in missing:
        group = next((g for g in arrived if naming.strip_suffix(g.name) == name), None)
        if group is None:
            continue
        older = same_in_file(group)
        if older is not None:
            group.user_remap(older)
            bpy.data.node_groups.remove(group)
            arrived.remove(group)
            group = older
        group[APPENDED] = True
        found[name] = group

    kept = []
    for group in list(arrived):
        if naming.strip_suffix(group.name) in found and found[naming.strip_suffix(group.name)] is group:
            continue
        older = same_in_file(group)
        if older is not None:
            group.user_remap(older)
            bpy.data.node_groups.remove(group)
        elif any(naming.strip_suffix(g.name) == naming.strip_suffix(group.name) for g in before):
            kept.append(group.name)
    if kept and report is not None:
        report.warn(category, "kept the appended helpers %s, because the file's same-named "
                              "ones differ" % ", ".join(sorted(kept)))
    return found


def fold_materials(arrived):
    """Materials an append brought that the addon appended before under the same name
    (a second copy of a template material) are folded onto the first; the rest are tagged."""
    for material in arrived:
        older = tagged([m for m in bpy.data.materials if m not in arrived],
                       naming.strip_suffix(material.name))
        if older is not None:
            material.user_remap(older)
            bpy.data.materials.remove(material)
        else:
            material[APPENDED] = True


# ------------------------------------------------------------------------------ head empties
# Only for a file set up by an earlier version, whose `GN_LightVectors` reads them (`modifiers.reads_head_bone`).

HEAD_ORIGIN = "Head Origin"
HEAD_CHILDREN = ("Head Forward", "Head Right", "Head Up")
LIGHT_DIRECTION = "Light Direction"
HEAD_ROLE = "ww_head_role"            # on a character's head empty: which template it copies


def head_name(name, character):
    return "%s %s" % (name, character)


def head_template(scene):
    """The template scene's own `Head Origin` (never bound to a character)."""
    return next((o for o in scene.objects if naming.strip_suffix(o.name) == HEAD_ORIGIN
                 and not o.get(CHARACTER_PROPERTY)), None)


def head_set(scene, character, collection=None):
    """This character's `Head Origin` and its three children: copies of the template's,
    in `collection` (else the scene root). {template name: object}; {} when the template
    scene has no head. A character that already has a set gets the same one back."""
    made = {obj[HEAD_ROLE]: obj for obj in scene.objects
            if obj.get(CHARACTER_PROPERTY) == character and obj.get(HEAD_ROLE)}
    if made:
        return made
    origin = head_template(scene)
    if origin is None:
        return {}
    home = collection if collection is not None else scene.collection
    copy = origin.copy()
    copy.name = head_name(HEAD_ORIGIN, character)
    copy[CHARACTER_PROPERTY] = character
    copy[HEAD_ROLE] = HEAD_ORIGIN
    home.objects.link(copy)
    made[HEAD_ORIGIN] = copy
    for child in origin.children:
        role = naming.strip_suffix(child.name)
        if role not in HEAD_CHILDREN:
            continue
        twin = child.copy()
        twin.name = head_name(role, character)
        twin[CHARACTER_PROPERTY] = character
        twin[HEAD_ROLE] = role
        twin.parent = copy
        twin.matrix_parent_inverse = child.matrix_parent_inverse.copy()
        home.objects.link(twin)
        made[role] = twin
    return made



def append_collection(path, name, report=None, category="effect"):
    """A compendium collection, appended whole; its node groups folded onto identical ones
    already in the file and its materials onto earlier copies, so a second character's
    set brings new objects only. The collection, or None (reported) when `path` has none."""
    before = set(bpy.data.collections)
    materials_before = set(bpy.data.materials)
    groups_before = list(bpy.data.node_groups)
    with bpy.data.libraries.load(str(path), link=False) as (source, target):
        if name not in source.collections:
            if report is not None:
                report.warn(category, "%s holds no collection named %s"
                                      % (Path(path).name, name))
            return None
        target.collections = [name]
    for group in [g for g in bpy.data.node_groups if g not in groups_before]:
        older = next((g for g in groups_before
                      if naming.strip_suffix(g.name) == naming.strip_suffix(group.name)
                      and signature(g) == signature(group)), None)
        if older is not None:
            group.user_remap(older)
            bpy.data.node_groups.remove(group)
    fold_materials([m for m in bpy.data.materials if m not in materials_before])
    return next((c for c in bpy.data.collections if c not in before
                 and naming.strip_suffix(c.name) == name), None)


def light_direction(scene):
    return next((o for o in scene.objects
                 if naming.strip_suffix(o.name) == LIGHT_DIRECTION), None)
