"""The library of saved game blocks: an effect block the user placed and tuned, kept to add again to any character.

**Saving** writes one `.blend` per block into `blocks/` in the model library's folder: a collection asset
(`WW Saved <name>`, under `Wuthering Waves/Library/Game blocks/<character>`) holding the block's own collection with
its objects, handle, materials, textures, timing strips and controls, as they are. What the block points at outside
itself is not written: its character (the bone parent, constraint targets, geometry-node object inputs) and the
scene's light. Each such reference is kept on the object by name and role, cleared for the write and put back at once.

**Adding** appends that collection under the chosen character's `Effects/<BP>_Blocks`, points every reference back
-- the character's armature (the bone the block sat on becomes the chosen socket; other bones by name), the light the
character reads -- registers it as an effect block, and moves it to the chosen frame. Node groups and images that are
already in the file are used instead of the appended copies. A state block is not saved here: it is wired into its
character's own materials and parts, so it cannot be moved to another body; a user preset (`recipes`) keeps it for the
same character.

The files live in the library's folder, so Blender's Asset Browser lists them too; adding them through the add-on
(Blocks ▸ Browse Saved Blocks) is what attaches them to a character.
"""

import json
import re
from pathlib import Path

import bpy

from . import asset_library

FOLDER = "blocks"
TOP = asset_library.ROOT_CATALOG + "/Library"
GAME_BLOCKS = TOP + "/Game blocks"
STATE_FILE = "blocks_state.json"
WRAPPER = "WW Saved "
META = "ww_saved_block"                 # on the saved collection: what the block was
REFS = "ww_saved_refs"                  # on a saved object, while in the file: what it pointed at outside
VERSION = 1
COLOUR = (0.24, 0.40, 0.46, 1.0)
SUFFIX = re.compile(r"^(.*)\.\d{3,}$")


def folder(create=True):
    base = asset_library.folder(create=create)
    path = Path(base) / FOLDER
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def clean_name(name):
    return "".join(c if c.isalnum() or c in " -_()" else "_" for c in str(name)).strip() or "Block"


def load_state():
    return asset_library.load_state(STATE_FILE).get("files") or {}


def save_state(files):
    asset_library.save_state({"files": files}, STATE_FILE)
    asset_library.write_catalogs(TOP, sorted({row["catalog"] for row in files.values()}))


def catalog_ids():
    """The catalog ids the saved-blocks shelf shows."""
    return {asset_library.catalog_id(row["catalog"]) for row in load_state().values()}


def saved():
    """[(file name, block name, character)] of the saved blocks whose file is there."""
    base = folder(create=False)
    return [(name, row.get("name"), row.get("owner_name")) for name, row in sorted(load_state().items())
            if (base / name).is_file()]


# ---------------------------------------------------------------------- what a block points at outside itself

def _is_light(obj, scene):
    from ..shading import own_light
    lights = {own_light.shared(scene)} | {own_light.own(a) for a in bpy.data.objects if a.type == "ARMATURE"}
    return obj in lights


def outside_refs(objects, armature, scene):
    """{object name: refs} of what each object points at outside `objects`: its parent, constraint targets and
    geometry-node object inputs, each by name with its role (`armature`, `light` or `other`)."""
    from ..core import modifiers

    def role(target):
        return "armature" if target == armature else "light" if _is_light(target, scene) else "other"

    found = {}
    for obj in objects:
        refs = {}
        if obj.parent is not None and obj.parent not in objects:
            refs["parent"] = {"name": obj.parent.name, "role": role(obj.parent), "type": obj.parent_type,
                              "bone": obj.parent_bone}
        for constraint in obj.constraints:
            target = getattr(constraint, "target", None)
            if target is not None and target not in objects:
                refs.setdefault("constraints", {})[constraint.name] = {
                    "name": target.name, "role": role(target), "bone": getattr(constraint, "subtarget", "")}
        for modifier in obj.modifiers:
            if modifier.type == "ARMATURE" and modifier.object is not None and modifier.object not in objects:
                refs.setdefault("armatures", {})[modifier.name] = {"name": modifier.object.name,
                                                                   "role": role(modifier.object)}
            if modifier.type != "NODES" or modifier.node_group is None:
                continue
            for item in modifier.node_group.interface.items_tree:
                if getattr(item, "socket_type", "") != "NodeSocketObject" or item.in_out != "INPUT":
                    continue
                value = modifiers.get_input(modifier, item.identifier)
                if value is not None and value not in objects:
                    refs.setdefault("inputs", []).append([modifier.name, item.identifier, value.name, role(value)])
        if refs:
            found[obj.name] = refs
    return found


def clear_refs(objects, refs):
    """Clear the outside references for the write. Returns what to put back (`restore_refs`)."""
    from ..core import modifiers
    undo = []
    for obj in objects:
        mine = refs.get(obj.name)
        if not mine:
            continue
        if "parent" in mine:
            undo.append(("parent", obj, obj.parent, obj.parent_type, obj.parent_bone,
                         obj.matrix_parent_inverse.copy(), obj.matrix_basis.copy()))
            obj.parent = None
        for name in mine.get("constraints") or {}:
            constraint = obj.constraints[name]
            undo.append(("constraint", obj, name, constraint.target))
            constraint.target = None
        for name in mine.get("armatures") or {}:
            undo.append(("armature", obj, name, obj.modifiers[name].object))
            obj.modifiers[name].object = None
        for name, identifier, _target, _role in mine.get("inputs") or []:
            modifier = obj.modifiers[name]
            undo.append(("input", obj, name, identifier, modifiers.get_input(modifier, identifier)))
            modifiers.set_input(modifier, identifier, None)
        obj[REFS] = json.dumps(mine)
    return undo


def restore_refs(undo):
    from ..core import modifiers
    for item in reversed(undo):
        kind, obj = item[0], item[1]
        if kind == "parent":
            _k, _o, parent, parent_type, bone, inverse, basis = item
            obj.parent = parent
            obj.parent_type = parent_type
            if parent_type == "BONE":
                obj.parent_bone = bone
            obj.matrix_parent_inverse = inverse
            obj.matrix_basis = basis
        elif kind == "constraint":
            obj.constraints[item[2]].target = item[3]
        elif kind == "armature":
            obj.modifiers[item[2]].object = item[3]
        elif kind == "input":
            modifiers.set_input(obj.modifiers[item[2]], item[3], item[4])
        if REFS in obj:
            del obj[REFS]


# ---------------------------------------------------------------------- saving

def save(armature, block_id, name, report):
    """Write effect block `block_id` of `armature` as a saved block named `name`. Returns the file's path or None."""
    from ..animation import block_handle, effect_blocks
    from . import block_catalog
    entry = effect_blocks.registry(armature).get(block_id)
    if entry is None:
        report.append("%s is not an effect block of the character" % block_id)
        return None
    collection = bpy.data.collections.get(entry.get("collection") or "")
    handle = bpy.data.objects.get(entry.get("handle") or "")
    if collection is None or handle is None:
        report.append("%s: its collection or handle is gone, so it cannot be saved" % block_id)
        return None
    scene = bpy.context.scene
    inside = set(collection.all_objects)
    loose = [o for o in block_handle.objects_of(entry) + [handle] if o not in inside]
    objects = inside | set(loose)
    owner_name = block_catalog.character_name(armature)
    meta = {"version": VERSION, "name": name, "block": block_id, "owner": block_catalog.owner_of(armature),
            "owner_name": owner_name, "socket": entry.get("socket"), "start": float(entry.get("start") or 0.0),
            "entry": entry, "fps": block_handle.fps(scene)}
    refs = outside_refs(objects, armature, scene)
    wrapper = bpy.data.collections.new(WRAPPER + name)
    wrapper.children.link(collection)
    for obj in loose:
        wrapper.objects.link(obj)
    wrapper[META] = json.dumps(meta)
    catalog = GAME_BLOCKS + "/" + asset_library.clean(owner_name)
    file_name = clean_name("%s - %s" % (owner_name, name)) + ".blend"
    target = folder() / file_name
    temp = target.with_suffix(".saving.blend")
    undo = []
    try:
        wrapper.asset_mark()
        wrapper.asset_data.catalog_id = asset_library.catalog_id(catalog)
        wrapper.asset_data.description = "%s's %s, saved from Blocks: add it to any character with Browse Saved " \
                                         "Blocks" % (owner_name, block_id)
        wrapper.asset_data.tags.new("game block")
        from . import block_catalog as catalog_module
        asset_library.set_preview(wrapper, catalog_module.text_tile(name, COLOUR))
        undo = clear_refs(objects, refs)
        bpy.data.libraries.write(str(temp), {wrapper}, fake_user=True, compress=asset_library.COMPRESS)
        temp.replace(target)
    finally:
        restore_refs(undo)
        wrapper.children.unlink(collection)
        for obj in loose:
            wrapper.objects.unlink(obj)
        bpy.data.collections.remove(wrapper)
        if temp.exists():
            temp.unlink()
    files = load_state()
    files[file_name] = {"name": name, "owner": meta["owner"], "owner_name": owner_name, "catalog": catalog,
                        "block": block_id, "objects": len(objects)}
    save_state(files)
    report.append("%s saved to the library as %s (%d object(s); %s)" % (block_id, name, len(objects), file_name))
    return target


def remove_saved(file_name):
    files = load_state()
    files.pop(file_name, None)
    path = folder(create=False) / file_name
    if path.is_file():
        path.unlink()
    save_state(files)


# ---------------------------------------------------------------------- adding

def _same_group(a, b):
    """Whether two node groups look alike: the same kind, sockets, node types and link count. A saved block that
    carries a different version of a group keeps its own copy."""
    def sockets(group):
        return [(item.item_type, getattr(item, "in_out", None), item.name, getattr(item, "socket_type", None))
                for item in group.interface.items_tree]
    return (a.bl_idname == b.bl_idname and len(a.nodes) == len(b.nodes) and len(a.links) == len(b.links)
            and sockets(a) == sockets(b)
            and sorted(n.bl_idname for n in a.nodes) == sorted(n.bl_idname for n in b.nodes))


def _dedupe(before_groups, before_images):
    """Appended node groups and images that the file already has (`<name>.001` of an existing `<name>`, a group with
    the same sockets and nodes, an image of the same file) give way to the existing ones. Returns the count."""
    count = 0
    for name in [n for n in bpy.data.node_groups.keys() if n not in before_groups]:
        found = SUFFIX.match(name)
        if found and found.group(1) in before_groups \
                and _same_group(bpy.data.node_groups[name], bpy.data.node_groups[found.group(1)]):
            group = bpy.data.node_groups[name]
            group.user_remap(bpy.data.node_groups[found.group(1)])
            bpy.data.node_groups.remove(group)
            count += 1
    for name in [n for n in bpy.data.images.keys() if n not in before_images]:
        found = SUFFIX.match(name)
        old = bpy.data.images.get(found.group(1)) if found else None
        image = bpy.data.images[name]
        if old is not None and bpy.path.abspath(old.filepath) == bpy.path.abspath(image.filepath):
            image.user_remap(old)
            bpy.data.images.remove(image)
            count += 1
    return count


def _retarget(objects, armature, socket, saved_socket, scene):
    """Point each object's outside references at the chosen character. Returns the references it could not place."""
    from ..core import modifiers
    from ..shading import own_light
    light = own_light.light_for(scene, armature)
    bones = armature.data.bones
    missing = []

    def target_of(ref):
        if ref.get("role") == "armature":
            return armature
        if ref.get("role") == "light":
            return light
        return bpy.data.objects.get(ref.get("name") or "")

    def bone_of(bone):
        if bone and bone == saved_socket and socket:
            return socket
        if bone and bones.get(bone) is not None:
            return bone
        return socket or ""

    for obj in objects:
        try:
            mine = json.loads(obj.get(REFS, "{}"))
        except ValueError:
            mine = {}
        parent = mine.get("parent")
        if parent:
            target = target_of(parent)
            inverse, basis = obj.matrix_parent_inverse.copy(), obj.matrix_basis.copy()
            obj.parent = target
            if target is not None and parent.get("type") == "BONE" and target == armature:
                bone = bone_of(parent.get("bone"))
                if bone:
                    obj.parent_type, obj.parent_bone = "BONE", bone
                else:
                    obj.parent_type = "OBJECT"
            elif target is not None:
                obj.parent_type = "OBJECT" if parent.get("type") == "BONE" else parent.get("type", "OBJECT")
            obj.matrix_parent_inverse, obj.matrix_basis = inverse, basis
            if target is None:
                missing.append("%s's parent %s" % (obj.name, parent.get("name")))
        for name, ref in (mine.get("constraints") or {}).items():
            constraint = obj.constraints.get(name)
            target = target_of(ref)
            if constraint is None or target is None:
                missing.append("%s's constraint %s" % (obj.name, name))
                continue
            constraint.target = target
            if hasattr(constraint, "subtarget") and target == armature:
                constraint.subtarget = bone_of(ref.get("bone"))
        for name, ref in (mine.get("armatures") or {}).items():
            modifier = obj.modifiers.get(name)
            if modifier is not None:
                modifier.object = target_of(ref)
        for name, identifier, target_name, role in mine.get("inputs") or []:
            modifier = obj.modifiers.get(name)
            target = target_of({"name": target_name, "role": role})
            if modifier is None or target is None:
                missing.append("%s's input %s" % (obj.name, target_name))
                continue
            modifiers.set_input(modifier, identifier, target)
        if REFS in obj:
            del obj[REFS]
    return missing


def _rename_tracks(holders, old, new):
    for holder in holders:
        data = getattr(holder, "animation_data", None)
        for track in (data.nla_tracks if data else []):
            if track.name == old:
                track.name = new
                for strip in track.strips:
                    if strip.name == old:
                        strip.name = new


def add(armature, file_name, start, socket, report):
    """Append saved block `file_name` onto `armature` from frame `start` (on `socket` when given, else the bone it
    was saved on, when the character has it). Returns the new block id or None."""
    from ..animation import block_handle, effect_blocks
    path = folder(create=False) / file_name
    if not path.is_file():
        report.append("%s is not in the library's folder any more" % file_name)
        return None
    scene = bpy.context.scene
    groups, images = set(bpy.data.node_groups.keys()), set(bpy.data.images.keys())
    with bpy.data.libraries.load(str(path), link=False) as (source, loaded):
        loaded.collections = [n for n in source.collections if n.startswith(WRAPPER)][:1]
    if not loaded.collections or loaded.collections[0] is None:
        report.append("%s holds no saved block" % file_name)
        return None
    wrapper = loaded.collections[0]
    try:
        meta = json.loads(wrapper.get(META, "{}"))
    except ValueError:
        meta = {}
    if not wrapper.children or meta.get("version") != VERSION:
        bpy.data.collections.remove(wrapper)
        report.append("%s was saved by another version and cannot be read" % file_name)
        return None
    collection = wrapper.children[0]
    home = effect_blocks.home_of(armature)
    home.children.link(collection)
    wrapper.children.unlink(collection)
    for obj in list(wrapper.objects):
        collection.objects.link(obj)
        wrapper.objects.unlink(obj)
    bpy.data.collections.remove(wrapper)
    shared = _dedupe(groups, images)
    objects = list(collection.all_objects)
    saved_socket = meta.get("socket")
    chosen = socket or (saved_socket if saved_socket and armature.data.bones.get(saved_socket) else None)
    missing = _retarget(objects, armature, chosen, saved_socket, scene)
    handle = next((o for o in objects if o.get(block_handle.HANDLE)), None)
    old_id = meta.get("block") or ""
    found = effect_blocks.registry(armature)
    base = meta.get("name") or old_id or "Saved block"
    block_id, n = base, 1
    while block_id in found:
        n += 1
        block_id = "%s.%d" % (base, n)
    entry = dict(meta.get("entry") or {})
    holders = ([handle] if handle is not None else []) + [o for o in objects if o is not handle]
    trees = {s.material.node_tree for o in objects for s in getattr(o, "material_slots", [])
             if s.material is not None and s.material.node_tree is not None}
    _rename_tracks(holders + list(trees), old_id, block_id)
    _rename_tracks(holders + list(trees), effect_blocks.TRACK % old_id, effect_blocks.TRACK % block_id)
    if handle is not None:
        handle.name = block_id + block_handle.HANDLE_SUFFIX
        handle[block_handle.HANDLE] = block_id
        handle[block_handle.OWNER] = armature.name
    collection.name = block_id
    old_start = float(meta.get("start") or entry.get("start") or 0.0)
    marker = scene.timeline_markers.new(block_id, frame=int(round(old_start)))
    entry.update(collection=collection.name, handle=handle.name if handle is not None else "", marker=marker.name,
                 objects=[o.name for o in objects if o is not handle], socket=chosen, start=old_start,
                 saved=file_name, clip=None, recipe=None,
                 key=entry.get("key") if meta.get("owner") == _owner(armature) else None)
    found[block_id] = entry
    effect_blocks.save(armature, found)
    block_handle.forget()
    if abs(start - old_start) > 1e-6:
        effect_blocks.retime(armature, block_id, start - old_start, 1.0, [])
    report.append("%s added from the library: %d object(s) on %s from frame %.1f%s%s" % (
        block_id, len(objects), chosen or "the character's origin", start,
        "; %d node group(s) and image(s) already in the file used" % shared if shared else "",
        "; not found: %s" % ", ".join(missing[:4]) if missing else ""))
    return block_id


def _owner(armature):
    from . import block_catalog
    return block_catalog.owner_of(armature)
