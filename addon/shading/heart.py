"""The Heart effect -- the compendium's `WW - Heart` material on every Heart JSON.

Aimisi's heart (`Fx01`) and AimisiGD's horn
(`Corn01`) are drawn by one hand-built material, `WW - Heart`, in the effect compendium:
`NG_HeartEffect` into `Translucency`. It is a template like the shader file's, routed by
`routing.is_heart`, copied, filled and assigned by the ordinary stages. What is special:

* it comes from the compendium, so it is appended before the material stage copies it (`prepare`)
* its texture nodes are **inside** node groups, some two levels down. A node group is shared
  data, so each copy gets its own copy of every group that holds a texture (`own_groups`) --
  otherwise filling one Heart, or switching its state, would change every other one and the
  template too
* one JSON key can feed several nodes: `FlowLight_NoiseTex` and `FlowLight_NoiseTex.Noise`
"""

from pathlib import Path

import bpy

from . import effect_compendium, fur, routing, textures
from ..core import naming

# Set on a material whose texture groups are its own copies (`own_groups`), so a texture is looked
# for inside them.
OWNS_GROUPS = "ww_owns_groups"
EFFECT_GROUP = "NG_HeartEffect"


def is_heart(material_json):
    return routing.is_heart(material_json)


# ------------------------------------------------------------------------------ the template

def prepare(ctx):
    """Append `WW - Heart` from the compendium, once, before the material stage needs it.

    Its groups arrive with it. Every one the file already holds is folded onto the file's
    copy **only when their interfaces and insides are identical** -- `Translucency` and
    `NG_GlassLensUV` do; a mismatch keeps the compendium's copy and is reported.
    """
    ctx.heart_template = None
    if not any(is_heart(m) for m in ctx.json.values()):
        return None
    ctx.heart_template = append_material(ctx, routing.HEART, "heart",
                                         "the Heart materials stay on the body shader")
    return ctx.heart_template


def append_material(ctx, material_name, category, consequence, source=None):
    """Append one material from the compendium, as a template the material stage copies.
    Returns it or None.

    Shared by every material template that comes from the compendium: the Heart, the
    EffectSpace material, the distortion, the monster overlays, the effect placer's masters
    and the model-effect refraction among them. Its groups arrive with it, and fold as
    `prepare` describes. `source`: another .blend to take it from (the PBR
    monster's `WW_Shader_MonsterPBR`, from the shader .blend).

    The template is kept (a fake user) and tagged, and a later character copies the one
    already in the file instead of appending another.
    """
    from ..core import multi
    kept_template = multi.tagged(bpy.data.materials, material_name)
    if kept_template is not None:
        return kept_template
    compendium = source or effect_compendium.compendium_path(ctx.shader_blend, ctx.compendium_blend)
    if compendium is None:
        ctx.report.warn(category, "%s was not found, so %s" % (effect_compendium.COMPENDIUM, consequence))
        return None

    before_groups = {group.name: group for group in bpy.data.node_groups}
    before_materials = set(bpy.data.materials)
    with bpy.data.libraries.load(str(compendium), link=False) as (source, target):
        if material_name not in source.materials:
            ctx.report.warn(category, "%s holds no material named %s, so %s"
                                      % (Path(compendium).name, material_name, consequence))
            return None
        target.materials = [material_name]
    template = next((m for m in bpy.data.materials if m not in before_materials
                     and naming.strip_suffix(m.name) == material_name), None)
    if template is None:
        ctx.report.warn(category, "%s did not arrive from %s"
                                  % (material_name, Path(compendium).name))
        return None

    folded, kept = [], []
    for group in [g for g in bpy.data.node_groups if g.name not in before_groups]:
        original = before_groups.get(naming.strip_suffix(group.name))
        if original is None:
            continue
        if fur.same(original, group):
            group.user_remap(original)
            folded.append(group.name)
            bpy.data.node_groups.remove(group)
        else:
            kept.append("%s (not %s)" % (group.name, original.name))
    if folded:
        ctx.report.note("%s: %s folded onto the identical copies already in the file"
                        % (category, ", ".join(sorted(folded))))
    if kept:
        ctx.report.warn(category, "kept the compendium's own groups, because the file's "
                                  "same-named ones differ: %s" % ", ".join(sorted(kept)))
    template[multi.APPENDED] = True
    multi.keep([template])
    from . import shader_assets
    shader_assets.complete(ctx)          # its images from the export, before anything copies it
    return template


# ------------------------------------------------------------------------------ own groups

def holds_textures(tree, memo):
    """Does this group, or any group inside it, hold an Image Texture node?"""
    if tree.name in memo:
        return memo[tree.name]
    memo[tree.name] = False            # a cycle cannot hold what it has not found yet
    found = any(n.type == "TEX_IMAGE" for n in tree.nodes) or any(
        n.type == "GROUP" and n.node_tree is not None and holds_textures(n.node_tree, memo)
        for n in tree.nodes)
    memo[tree.name] = found
    return found


def own_groups(material):
    """Give `material` its own copy of every group that holds a texture.

    A group used many times in one place (`Heart_FlowLight`, twenty times) is copied once
    and every use pointed at the copy. Returns the copies.
    """
    memo, copies = {}, {}

    def owned(tree):
        for node in tree.nodes:
            group = node.node_tree if node.type == "GROUP" else None
            if group is None or not holds_textures(group, memo):
                continue
            if group.name not in copies:
                copy = group.copy()
                copies[group.name] = copy
                owned(copy)
            node.node_tree = copies[group.name]

    owned(material.node_tree)
    material[OWNS_GROUPS] = True
    return list(copies.values())


def trees_of(material):
    """The material's tree and every group it owns, top first.

    Only groups that hold a texture are followed: those are exactly the ones `own_groups`
    copied. `Translucency` and the other shared helpers are not the material's own.
    """
    if not material.get(OWNS_GROUPS):
        return [material.node_tree]
    trees, seen, memo = [], set(), {}

    def walk(tree):
        if tree is None or tree.name in seen:
            return
        seen.add(tree.name)
        trees.append(tree)
        for node in tree.nodes:
            if (node.type == "GROUP" and node.node_tree is not None
                    and holds_textures(node.node_tree, memo)):
                walk(node.node_tree)

    walk(material.node_tree)
    return trees


def key_of(node_name):
    """The JSON key a texture node takes: its name up to the first dot, so
    `FlowLight_NoiseTex.Noise` takes `FlowLight_NoiseTex`."""
    return node_name.split(".", 1)[0]


def texture_nodes(material, key):
    """Every Image Texture node in the material, or in a group it owns, taking `key`."""
    return [node for tree in trees_of(material) for node in tree.nodes
            if node.type == "TEX_IMAGE" and key_of(node.name) == key]


def place(material, key, image):
    """The image into every node taking `key`. Returns how many took it."""
    nodes = texture_nodes(material, key)
    for node in nodes:
        node.image = image
    return len(nodes)


def check_template(ctx, material):
    """Every key the router expects has a node, and every node has a key."""
    present = {key_of(n.name) for tree in trees_of(material) for n in tree.nodes
               if n.type == "TEX_IMAGE"}
    missing = [k for k in routing.HEART_TEXTURES if k not in present]
    extra = sorted(present - set(routing.HEART_TEXTURES))
    if missing:
        ctx.report.warn("heart", "%s has no texture node for %s"
                                 % (material.name, ", ".join(missing)))
    if extra:
        ctx.report.warn("heart", "%s has texture node(s) the router does not know: %s"
                                 % (material.name, ", ".join(extra)))


def unused_keys(ctx, name, material):
    """JSON textures with no node. `Heart_Mask` has none in the template."""
    known = set(routing.HEART_TEXTURES)
    material_json = ctx.json[name]
    aliases = {v for k, v in material_json.textures.items() if k in known}
    unused = sorted(k for k, v in material_json.textures.items()
                    if k not in known and v not in aliases and not k.startswith("T_"))
    if unused:
        ctx.report.note("heart: %s -- JSON texture(s) with no node: %s"
                        % (material.name, ", ".join(unused)))


# ------------------------------------------------------------------------------ states

AS_BUILT = "ww_heart_as_built"


def snapshot(material):
    """Remember the copy as it came from the template: every texture node's image
    (file, colour space, alpha) and every unlinked input of the effect group.

    Stored on the material, so it outlives the run and does not depend on the template
    staying in the file.
    """
    images = {}
    for tree in trees_of(material):
        for node in tree.nodes:
            if node.type == "TEX_IMAGE" and node.image is not None:
                images["%s|%s" % (tree.name, node.name)] = {
                    "name": node.image.name,
                    "path": node.image.filepath,
                    "colorspace": node.image.colorspace_settings.name,
                    "alpha": node.image.alpha_mode}
    inputs = {}
    effect = effect_node(material)
    for socket in effect.inputs if effect is not None else ():
        if socket.is_linked or not hasattr(socket, "default_value"):
            continue
        value = socket.default_value
        inputs[socket.identifier] = list(value) if hasattr(value, "__len__") else value
    material[AS_BUILT] = {"images": images, "inputs": inputs}


def effect_node(material):
    for node in material.node_tree.nodes:
        if (node.type == "GROUP" and node.node_tree is not None
                and naming.strip_suffix(node.node_tree.name) == EFFECT_GROUP):
            return node
    return None


def separate(material):
    """A plain copy of a Heart shares the groups that hold its textures with the original, so filling the copy would
    change both: the copy gets its own, and its snapshot names them. Nothing for any other material."""
    if not material.get(OWNS_GROUPS):
        return
    before = [tree.name for tree in trees_of(material)]
    own_groups(material)
    renamed = dict(zip(before, (tree.name for tree in trees_of(material)), strict=True))
    built = material.get(AS_BUILT)
    if built is not None:
        built = built.to_dict()
        built["images"] = {"%s|%s" % (renamed.get(tree, tree), node): entry for (tree, node), entry in
                           ((key.split("|", 1), entry) for key, entry in built["images"].items())}
        material[AS_BUILT] = built


def reset(material):
    """Back to the snapshot, before Toggle State writes the next state.

    Without it a key one state names and the other does not would keep the old state's image
    or value: AimisiGD's `Corn03` names `FlowLight_NoiseTex` and `Corn01` does not, so going
    back would leave `Corn03`'s texture on `Corn01`.
    """
    built = material.get(AS_BUILT)
    if built is None:
        return False
    trees = {tree.name: tree for tree in trees_of(material)}
    for key, entry in built["images"].items():
        tree_name, node_name = key.split("|", 1)
        node = trees[tree_name].nodes.get(node_name) if tree_name in trees else None
        if node is None:
            continue
        from . import fx
        image = fx.restore_image(entry)
        if image is None:
            continue
        textures.set_colorspace(image, entry["colorspace"])
        textures.set_alpha_mode(image, entry["alpha"])
        node.image = image
    effect = effect_node(material)
    if effect is not None:
        by_id = {s.identifier: s for s in effect.inputs}
        for identifier, value in built["inputs"].items():
            socket = by_id.get(identifier)
            if socket is not None and not socket.is_linked:
                socket.default_value = value
    return True
