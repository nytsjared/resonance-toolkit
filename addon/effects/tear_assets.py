"""What the tears are made of: the table, the templates, the meshes and textures from the export, and the material
copies.

The bead and the lid tear use meshes the FModel fork's Essentials > Shader assets writes into the user's export (listed in
`data/shader_assets.json`); the textures come from there too. The templates (`WW_CharTranslucent`, `WW_OutlineFlat`,
`WW_ES_Master` and the geometry groups) are appended from the effects file or the shader file when this file lacks
them. Every value the look depends on is written on the copy, never left to a template's own default.
"""

import functools
import json
import os
from pathlib import Path

import bpy

from ..core import modifiers, naming

TABLE = Path(__file__).resolve().parents[1] / "data" / "tears.json"
TAG = "ww_tear"                       # on every tear object and material: what it is (bead, lid, cheek, ...)
OWNER = "ww_tear_owner"               # on every tear object: the character's armature name
SIDE = "ww_tear_side"                 # on every tear object: "right" or "left"


class TearError(Exception):
    """Place cannot go on: the message says what is missing."""


@functools.lru_cache(maxsize=1)
def table():
    return json.loads(TABLE.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------- templates

def _sources(ctx):
    """The files to append from, the effects file first."""
    found = []
    for path in (getattr(ctx, "compendium_blend", None), getattr(ctx, "shader_blend", None)):
        if path is not None and os.path.isfile(str(path)) and path not in found:
            found.append(path)
    if getattr(ctx, "compendium_blend", None) is None and getattr(ctx, "shader_blend", None) is not None:
        from ..shading import effect_compendium
        beside = effect_compendium.compendium_path(ctx.shader_blend)
        if beside is not None and os.path.isfile(str(beside)) and beside not in found:
            found.insert(0, beside)
    return found


def ensure(ctx, groups=(), materials=()):
    """The node groups and materials named, appended from the effects file or the shader file when this file lacks
    them. Returns {name: datablock}; raises TearError naming what no file has."""
    wanted = [("g", n) for n in groups] + [("m", n) for n in materials]

    def present(kind, name):
        return naming.find(bpy.data.node_groups if kind == "g" else bpy.data.materials, name)

    missing = [(k, n) for k, n in wanted if present(k, n) is None]
    for path in _sources(ctx):
        if not missing:
            break
        with bpy.data.libraries.load(str(path), link=False) as (source, target):
            for kind, name in missing:
                pool, into = (source.node_groups, target.node_groups) if kind == "g" else \
                    (source.materials, target.materials)
                if name in pool:
                    into.append(name)
        arrived = [(k, n) for k, n in missing if present(k, n) is not None]
        if arrived:
            ctx.report.note("tears: appended %s from %s" % (", ".join(n for _k, n in arrived), Path(path).name))
        missing = [(k, n) for k, n in missing if present(k, n) is None]
    if missing:
        raise TearError("%s not in this file, the effects file or the shader file" % ", ".join(n for _k, n in missing))
    found = {n: present(k, n) for k, n in wanted}
    for block in found.values():
        if isinstance(block, bpy.types.Material):
            block.use_fake_user = True          # kept as the template for the next tear
        elif isinstance(block, bpy.types.GeometryNodeTree) and not block.is_modifier:
            block.is_modifier = True
    return found


# ---------------------------------------------------------------------- the export

def texture(ctx, package, colorspace):
    """The export's image for a package (cached by file), in `colorspace`; None when the export lacks it."""
    from ..shading import shader_assets, textures
    image = shader_assets.load(ctx, package)
    if image is None:
        return None
    textures.set_colorspace(image, colorspace)
    return image


def mesh(ctx, package, name):
    """A new mesh object of the export's `.uemodel` for a package, unparented, with no modifiers and only its first
    UV map renamed `UV0` when needed. Everything else the import made (an armature, empties) is removed."""
    from ..importer import ueformat
    from ..shading import shader_assets
    path = shader_assets.mesh_file(ctx, package)
    if path is None:
        raise TearError("%s.uemodel is not in the export: run the FModel fork's Essentials > Shader assets"
                        % package.rsplit("/", 1)[-1])
    before = set(bpy.data.objects)
    ueformat.import_model(path, report=ctx.report, scene=ctx.scene)
    made = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in made if o.type == "MESH"]
    if not meshes:
        for obj in made:
            bpy.data.objects.remove(obj, do_unlink=True)
        raise TearError("the import of %s made no mesh" % path.name)
    obj = max(meshes, key=lambda o: len(o.data.vertices))
    for other in made:
        if other is not obj:
            data = other.data
            bpy.data.objects.remove(other, do_unlink=True)
            if data is not None and data.users == 0 and isinstance(data, (bpy.types.Mesh, bpy.types.Armature)):
                (bpy.data.meshes if isinstance(data, bpy.types.Mesh) else bpy.data.armatures).remove(data)
    obj.parent = None
    obj.matrix_world.identity()
    for modifier in list(obj.modifiers):
        obj.modifiers.remove(modifier)
    obj.vertex_groups.clear()
    for collection in list(obj.users_collection):
        collection.objects.unlink(obj)
    obj.name = obj.data.name = name
    layers = obj.data.uv_layers
    if layers and naming.strip_suffix(layers[0].name) != "UV0" and layers.get("UV0") is None:
        layers[0].name = "UV0"
    return obj


def weld(obj, distance):
    """Merge the vertices closer than `distance`: the import splits the mesh at its UV seams, where the outline shell
    would crack. Returns (vertices before, after)."""
    import bmesh
    data = obj.data
    bm = bmesh.new()
    bm.from_mesh(data)
    before = len(bm.verts)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=distance)
    after = len(bm.verts)
    bm.to_mesh(data)
    bm.free()
    data.update()
    return before, after


# ---------------------------------------------------------------------- materials

def _put(socket, value):
    if isinstance(value, (list, tuple)):
        value = tuple(value)
        if socket.type == "RGBA" and len(value) == 3:
            value = value + (1.0,)
        socket.default_value = value
    elif isinstance(value, bool):
        socket.default_value = value if socket.type == "BOOLEAN" else float(value)
    elif socket.type == "VECTOR":
        socket.default_value = (value, value, value)
    elif socket.type == "RGBA":
        socket.default_value = (value, value, value, 1.0)
    else:
        socket.default_value = value


def _write(ctx, node, values, what):
    missing = []
    for name, value in values.items():
        socket = node.inputs.get(name)
        if socket is None or not hasattr(socket, "default_value"):
            missing.append(name)
            continue
        if socket.is_linked:
            continue
        _put(socket, value)
    if missing:
        ctx.report.warn("effect", "tears: %s has no input %s" % (what, ", ".join(missing)))


def translucent(ctx, name, template):
    """A copy of `WW_CharTranslucent` with the tear's values (the bead and the cheek streak share the look)."""
    spec = table()["translucent"]
    found = naming.find(bpy.data.materials, name)
    material = found if found is not None else template.copy()
    material.name = name
    material[TAG] = "translucent"
    material.use_fake_user = False
    nodes = material.node_tree.nodes
    ramp = nodes.get(spec["ramp_node"])
    image = texture(ctx, spec["ramp"], "sRGB")
    if ramp is None:
        ctx.report.warn("effect", "tears: %s has no node %s" % (template.name, spec["ramp_node"]))
    elif image is None:
        ctx.report.warn("texture", "tears: %s is not in the export, the ramp stays empty (the tear reads darker): run "
                                   "Essentials > Shader assets" % spec["ramp"].rsplit("/", 1)[-1])
    else:
        ramp.image = image
    for key in ("surface", "colour"):
        node = nodes.get(spec[key + "_node"])
        if node is None:
            ctx.report.warn("effect", "tears: %s has no node %s" % (template.name, spec[key + "_node"]))
            continue
        _write(ctx, node, spec[key], material.name)
    effects = nodes.get(spec["effects_node"])
    if effects is not None:
        from ..shading import outlines
        width, height = outlines.view_size(ctx.scene)
        _write(ctx, effects, {"ViewSizeX": int(width), "ViewSizeY": int(height)}, material.name)
    return material


def ring(ctx, name, template):
    """A copy of `WW_OutlineFlat` with the ring colour."""
    spec = table()["bead"]["ring"]
    found = naming.find(bpy.data.materials, name)
    material = found if found is not None else template.copy()
    material.name = name
    material[TAG] = "ring"
    material.use_fake_user = False
    node = material.node_tree.nodes.get(spec["colour_node"])
    if node is None or node.inputs.get("Color") is None:
        ctx.report.warn("effect", "tears: %s has no %s colour" % (template.name, spec["colour_node"]))
    else:
        node.inputs["Color"].default_value = tuple(spec["colour"])
    return material


def lid(ctx, name, template):
    """A copy of `WW_ES_Master`: every unlinked input of its `NG_ES_Master` back to the group's default (the
    template carries another effect's values), then the lid tear's values, the images and the switches off."""
    spec = table()["lid"]
    found = naming.find(bpy.data.materials, name)
    material = found if found is not None else template.copy()
    material.name = name
    material[TAG] = "lid"
    material.use_fake_user = False
    tree = material.node_tree
    node = next((n for n in tree.nodes if n.type == "GROUP" and n.node_tree is not None
                 and naming.same(n.node_tree.name, spec["group"])), None)
    if node is None:
        raise TearError("%s has no %s node" % (template.name, spec["group"]))
    defaults = {i.identifier: i for i in node.node_tree.interface.items_tree
                if getattr(i, "item_type", "") == "SOCKET" and i.in_out == "INPUT"}
    for socket in node.inputs:
        item = defaults.get(socket.identifier)
        if socket.is_linked or item is None or not hasattr(item, "default_value") \
                or not hasattr(socket, "default_value"):
            continue
        value = item.default_value
        socket.default_value = tuple(value) if hasattr(value, "__len__") and not isinstance(value, str) else value
    _write(ctx, node, spec["values"], material.name)
    for group_name, switch in spec["off_groups"].items():
        for other in tree.nodes:
            if other.type == "GROUP" and other.node_tree is not None and naming.same(other.node_tree.name, group_name) \
                    and other.inputs.get(switch) is not None:
                _put(other.inputs[switch], False)
    labelled = {n.label or n.name: n for n in tree.nodes if n.type == "TEX_IMAGE"}
    for label, (package, extension) in spec["images"].items():
        image_node = labelled.get(label)
        if image_node is None:
            ctx.report.warn("effect", "tears: %s has no image node %s" % (template.name, label))
            continue
        image = texture(ctx, package, "Non-Color")
        if image is None:
            ctx.report.warn("texture", "tears: %s is not in the export, %s stays as it was: run Essentials > Shader assets"
                            % (package.rsplit("/", 1)[-1], label))
            continue
        image_node.image = image
        image_node.interpolation = "Linear"
        image_node.extension = extension
    material.use_backface_culling = False
    return material


# ---------------------------------------------------------------------- modifiers

def node_modifier(obj, group, name=None):
    modifier = obj.modifiers.new(name=name or naming.strip_suffix(group.name), type="NODES")
    modifier.node_group = group
    return modifier


def set_inputs(ctx, modifier, values):
    ids = modifiers.input_identifiers(modifier.node_group)
    missing = [k for k in values if k not in ids]
    for key, value in values.items():
        if key in ids:
            modifiers.set_input(modifier, ids[key], tuple(value) if isinstance(value, list) else value)
    if missing:
        ctx.report.warn("modifier", "tears: %s has no input %s" % (modifier.node_group.name, ", ".join(missing)))


def light_vectors(ctx, obj, like):
    """A `GN_LightVectors` with the same inputs as the character's face has (its head and light)."""
    group = ensure(ctx, groups=(modifiers.LIGHT_VECTORS,))[modifiers.LIGHT_VECTORS]
    modifier = node_modifier(obj, group)
    source = next((m for m in (like.modifiers if like is not None else ()) if m.type == "NODES"
                   and m.node_group is not None and naming.same(m.node_group.name, modifiers.LIGHT_VECTORS)), None)
    if source is None:
        ctx.report.warn("modifier", "tears: the face has no %s to copy; %s reads the group's defaults"
                        % (modifiers.LIGHT_VECTORS, obj.name))
        return modifier
    for item in group.interface.items_tree:
        if getattr(item, "item_type", "") != "SOCKET" or item.in_out != "INPUT" \
                or item.socket_type == "NodeSocketGeometry":
            continue
        identifier = item.identifier
        value = modifiers.get_input(source, identifier)
        if value is not None:
            modifiers.set_input(modifier, identifier, value)
    return modifier
