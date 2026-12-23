"""The world .blend that map import appends from, and its version check.

Map import takes its node groups and scene materials from the world .blend only; character setup keeps taking
them from the shader .blend. The world .blend is the one chosen in the preferences, else the package's file beside the
shader .blend (found by its name, then by its version mark), else the add-on's own copy.
"""

from ..core import package, paths, prefs


def world_blend(context=None, shader_blend=None):
    """The world .blend to use, or None when there is none.

    The preferences' choice first; else the one beside `shader_blend` (default: the shader .blend in use); else the
    add-on's own copy, when no shader .blend is passed.
    """
    chosen = prefs.world_blend_choice(context)
    if chosen is not None:
        return chosen
    given = paths.to_path(shader_blend) if shader_blend is not None else None
    in_use = given or prefs.shader_blend(context)
    found = package.beside(in_use, package.WORLD) if in_use is not None else None
    return found if found is not None or given is not None else package.shipped(package.WORLD)


MISSING = ("no world .blend was found: choose ResonanceToolkit_World.blend in the add-on's preferences, or put it "
           "beside the shader .blend")


def precheck(world):
    """Why map import cannot start for want of the world .blend, or "" when it is there."""
    world = paths.to_path(world)
    return "" if world is not None and world.is_file() else MISSING


def version_line(world):
    """One report line when the world .blend is unmarked, of another part, another major version or older; "" when
    it is current. Never stops an import."""
    return package.check(world, package.WORLD)


# What map import takes from the world .blend.
INSTANCER = "GN_MapInstancer"
PLACEHOLDER = "WW_MapUndecoded"


def _base_name(name):
    """A datablock name without Blender's `.001` suffix."""
    head, dot, tail = name.rpartition(".")
    return head if dot and len(tail) == 3 and tail.isdigit() else name


def _retarget(trees, block, kept):
    """Point the nodes and inputs of `trees` that use `block` at `kept`."""
    for tree in trees:
        for node in tree.nodes:
            for attribute in ("node_tree", "image"):
                if getattr(node, attribute, None) == block:
                    setattr(node, attribute, kept)
            for socket in node.inputs:
                if socket.type in ("IMAGE", "MATERIAL", "OBJECT", "COLLECTION") and                         getattr(socket, "default_value", None) == block:
                    socket.default_value = kept


def _fold_duplicates(collection, before, trees=()):
    """Datablocks the append brought in under a `.001` name whose plain name was already there are replaced by the
    one already in the file, so the scene keeps one of each. Only the appended blocks can use such a copy, so their
    node trees (`trees`) are pointed at the kept one first; the remap over the whole file, slow in a file with many
    materials, is left for a copy something else still uses."""
    for block in [b for b in collection if b.name not in before]:
        base = _base_name(block.name)
        if base != block.name and base in before:
            kept = collection.get(base)
            if kept is not None and kept != block:
                _retarget(trees, block, kept)
                if block.users:
                    block.user_remap(kept)
                if isinstance(trees, list):
                    trees[:] = [tree for tree in trees if tree != block]
                collection.remove(block)


SKY_WORLD = "WW_SceneSky"


def append(world, groups=(INSTANCER,), materials=(PLACEHOLDER,), worlds=()):
    """The named node groups, materials and worlds, from the scene when already there, else appended from `world`.

    Returns ({name: datablock}, [names the world .blend lacks]). Groups and images the appended items bring along
    that the scene already has are folded onto the scene's copies, never kept as `.001`.
    """
    import bpy
    found, missing = {}, []
    kinds = (("node_groups", groups), ("materials", materials), ("worlds", worlds))
    wanted = {kind: [n for n in names if getattr(bpy.data, kind).get(n) is None] for kind, names in kinds}
    if any(wanted.values()):
        folded = ("node_groups", "materials", "images", "worlds")
        before = {kind: {b.name for b in getattr(bpy.data, kind)} for kind in folded}
        with bpy.data.libraries.load(str(world), link=False) as (source, target):
            for kind, names in wanted.items():
                setattr(target, kind, [n for n in names if n in getattr(source, kind)])
        trees = [b for b in bpy.data.node_groups if b.name not in before["node_groups"]]
        for kind in ("materials", "worlds"):
            trees += [b.node_tree for b in getattr(bpy.data, kind) if b.name not in before[kind] and b.node_tree]
        for kind in folded:
            _fold_duplicates(getattr(bpy.data, kind), before[kind], trees)
    for kind, names in kinds:
        for name in names:
            block = getattr(bpy.data, kind).get(name)
            found[name] = block
            if block is None:
                missing.append(name)
    return found, missing
