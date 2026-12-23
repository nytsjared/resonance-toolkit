"""`M_VlomeCloud_VFX`: Lili's ray-marched volume cloud, a Niagara mesh particle (a unit cube) drawn by
`WW_VolumeCloud` (group `NG_VolumeCloud`).

The material is the row's ordinary fill: an interface reset, then the chain through the row's `key_map` (the
group's English inputs from the JSON's names; Vector inputs x, y, z, `.w` keys the 4th component into a Float), the
two volume textures as their slice atlases (`effect_materials.volume_image`), the engine noise `Jitter Noise` from the
row's `images_fixed`, and `SceneLightColor` / `Ambient Color` linked to `WW_SceneColors` by the reset. The template
keeps its own render settings (Blended, no Transparency Overlap, no transparent shadow). The particle values reach the
group as the mesh's attributes (the template's `Particle Inputs` links), so the copy holds none.

Per placed object, last in the stack (the row's `mesh` block):

1. `GN_LightVectors` first (the scene light's direction).
2. `GN_NiagaraTable`: the renderer's curve table, else one with no table holding the transforms file's constants;
   `Write DP0`, `Write DP1`, `Write Particle Color` on. A Dynamic Parameter neither the table nor the file gives takes
   `NG_VolumeCloud`'s own defaults (its `DP0.x` ... inputs), noted: without the attribute the density reads 0.
3. `GN_VolumeCloudProxy` last: the cube's frame from `rest_position` and the near cap when the camera is inside.

The object keeps `rest_position` and casts no shadow. The scene gets the viewport / render properties
(`volume_cloud_scene`).
"""

from ...core import modifiers, naming, package
from .. import row_engine

MASTER = "M_VlomeCloud_VFX"
INSTALLER = package.OLDER_COMPENDIUM
TABLE_GROUP = "GN_NiagaraTable"
DP_COMPONENTS = ("x", "y", "z", "w")


# The rebuilt permutation's statics, on in all three MIs: the group is that permutation (the custom light direction is
# the scene's light; `UseCustomLightColor` changes no code: one shader map serves all three).
DECODED_ON = ("用于 Niagara 粒子", "UseNiagaraParameter", "自定义包围盒",
              "UseCustomTransform", "双倍步数 更精细更慢",
              "用自定义光方向", "启用溶解", "裁掉底部")
NO_CODE = ("UseCustomLightColor",)


def handles(master):
    return master == MASTER


def honoured(master):
    """The statics the group is built with (not `switches_not_in_group`)."""
    return DECODED_ON + NO_CODE if handles(master) else ()


def after_fill(ctx, material, node, master, view, material_json, where):
    """A chain that turns one of the rebuilt statics off is another permutation: drawn as the rebuilt one, reported."""
    if not handles(master):
        return []
    off = [name for name in DECODED_ON if view.switches.get(name) is False]
    if off:
        row_engine.code(ctx, "warn", "permutation_not_decoded", "%s: the chain turns off %s; only the permutation with "
                        "them on is supported" % (where, ", ".join(off)))
    return off


def particle_values(info, particle):
    """The values reach the copy as the table's attributes: none on the copy, one copy per MI."""
    return {} if info is not None and handles(info.master) else particle


def mesh_block(master):
    block = row_engine.row_of(master).get("mesh")
    return block if isinstance(block, dict) else {}


def cloud_material(mesh):
    return next((s.material for s in mesh.material_slots if s.material is not None
                 and handles(s.material.get("ww_master"))), None)


def find_modifier(mesh, group_name):
    return next((m for m in mesh.modifiers if m.type == "NODES" and m.node_group is not None
                 and naming.strip_suffix(m.node_group.name) == group_name), None)


def add_group(ctx, mesh, group_name, where):
    """`group_name` as a modifier on `mesh` (found, else appended from the file or the compendium)."""
    found = find_modifier(mesh, group_name)
    if found is not None:
        return found
    if group_name == modifiers.LIGHT_VECTORS:
        made = modifiers.add_modifier(ctx, mesh, group_name, group_name)
        if made is not None:
            modifiers.fill_light_vectors(ctx, made)
        return made
    from . import refraction_mp
    group = refraction_mp.groups_named(ctx, (group_name,)).get(group_name)
    if group is None:
        row_engine.code(ctx, "warn", "volume_cloud_install", "%s: %s is not in the compendium (%s)"
                        % (where, group_name, INSTALLER))
        return None
    made = mesh.modifiers.new(group_name, "NODES")
    made.node_group = group
    return made


def dp_defaults(material):
    """{n: (x, y, z, w)} from a cloud copy's `NG_VolumeCloud` `DPn.x` ... interface defaults, n = 0, 1 (the master's
    own Dynamic Parameter defaults, as the curve tables take them for an unbound parameter); {} for any other material.
    A component the group has no input for is one the shader never reads: 0."""
    from .. import effect_materials
    if material is None or not handles(material.get("ww_master")):
        return {}
    node = effect_materials.group_node(material)
    if node is None or node.node_tree is None:
        return {}
    items = {i.name: i for i in node.node_tree.interface.items_tree
             if getattr(i, "item_type", "") == "SOCKET" and i.in_out == "INPUT"}
    found = {}
    for n in (0, 1):
        names = ["DP%d.%s" % (n, c) for c in DP_COMPONENTS]
        if any(name in items for name in names):
            found[n] = tuple(float(items[name].default_value) if name in items else 0.0 for name in names)
    return found


def file_constants(record):
    """{input: value} of a table-less `GN_NiagaraTable` from the transforms file's constants: the particle colour (an
    unbound or runtime one white) and each bound constant Dynamic Parameter, its writes on."""
    from .. import curve_tables, niagara_values
    inputs = (record or {}).get("materialInputs") if isinstance((record or {}).get("materialInputs"), dict) else {}
    colour = inputs.get("color") if isinstance(inputs.get("color"), dict) else None
    value = niagara_values.constant(colour) if colour is not None and colour.get("source") \
        not in niagara_values.UNBOUND else None
    found = {"Particle Color": tuple((list(value) + [1.0] * 4)[:4]) if value is not None else curve_tables.WHITE}
    for n in (0, 1):
        entry = inputs.get("dynamic%d" % n) if isinstance(inputs.get("dynamic%d" % n), dict) else None
        unbound = entry is None or entry.get("source") in niagara_values.UNBOUND or entry.get("bindingInJson") is False
        value = None if unbound else niagara_values.constant(entry)
        if value is not None:
            found["DP%d" % n] = tuple((list(value) + [0.0] * 4)[:4])
            found["Write DP%d" % n] = True
    return found


def table_settings(ctx, table, made, step, material, where):
    """The table modifier's constants and writes: a table-less one made here (`made`) takes the transforms file's
    constants; the row's writes on, a Dynamic Parameter nothing gives from the group's defaults."""
    from .. import curve_tables
    ids = modifiers.input_identifiers(table.node_group)
    settings = {}
    if made:
        settings.update(file_constants(((step or {}).get("particle") or {}).get("record")))
        settings.update({"Life Gate": False, "Write Position": False, "Scale": (1.0, 1.0, 1.0)})
    writes = dict(mesh_block(MASTER).get("table") or {})
    defaults = dp_defaults(material)
    for n in (0, 1):
        write = "Write DP%d" % n
        # Given: by the file's constants on a table made here, else by what the curve table step turned on.
        given = ("DP%d" % n) in settings if made else bool(modifiers.get_input(table, ids[write])) \
            if write in ids else False
        if writes.get(write) and not given and n in defaults:
            settings["DP%d" % n] = defaults[n]
            row_engine.code(ctx, "note", "volume_cloud_dp_default", "%s: DP%d from neither the table nor the "
                            "transforms file: NG_VolumeCloud's own %s" % (where, n, defaults[n]))
    settings.update(writes)
    curve_tables.set_inputs(ctx, table, settings, where)
    return settings


def apply(ctx, mesh, step, where):
    """The object settings and the stack on a placed cloud mesh, last. Returns the modifiers in the stack."""
    from .. import curve_tables
    from .. import volume_cloud_scene
    material = cloud_material(mesh)
    if material is None:
        return []
    block = mesh_block(MASTER)
    if "rest_position" in block:
        mesh.add_rest_position_attribute = bool(block["rest_position"])
    if "shadow" in block:
        mesh.visible_shadow = bool(block["shadow"])
    for index, group_name in enumerate(block.get("first") or ()):
        modifier = add_group(ctx, mesh, group_name, where)
        if modifier is not None:
            mesh.modifiers.move(list(mesh.modifiers).index(modifier), index)
    table = curve_tables.table_modifier(mesh)
    made = table is None
    if made:
        table = add_group(ctx, mesh, TABLE_GROUP, where)
        if table is not None:
            row_engine.code(ctx, "note", "volume_cloud_no_table", "%s: no curve table for this renderer: %s with "
                            "the transforms file's constants" % (where, TABLE_GROUP))
    if table is not None:
        table_settings(ctx, table, made, step, material, where)
    for group_name in block.get("last") or ():
        modifier = add_group(ctx, mesh, group_name, where)
        if modifier is not None:
            mesh.modifiers.move(list(mesh.modifiers).index(modifier), len(mesh.modifiers) - 1)
            if not modifier.node_group.is_modifier:
                row_engine.code(ctx, "warn", "volume_cloud_install", "%s: %s is not a modifier group (%s)"
                                % (where, group_name, INSTALLER))
    scene = getattr(ctx, "scene", None)
    if volume_cloud_scene.setup(scene):
        row_engine.code(ctx, "note", "volume_cloud_scene", "%s: %s %s (fast viewport), %s %s, %s driven by the frame"
                        % (scene.name, volume_cloud_scene.FAST, volume_cloud_scene.VIEWPORT,
                           volume_cloud_scene.RESOLUTION, tuple(scene[volume_cloud_scene.RESOLUTION]),
                           volume_cloud_scene.JITTER_FRAME))
    if scene is not None and getattr(scene, "camera", None) is None:
        row_engine.code(ctx, "note", "volume_cloud_no_camera", "%s: the scene has no camera, so the near cap is not "
                        "made until one is set" % where)
    stack = [naming.strip_suffix(m.node_group.name) if m.type == "NODES" and m.node_group is not None else m.type
             for m in mesh.modifiers]
    row_engine.code(ctx, "note", "volume_cloud", "%s: %s; rest_position %s, shadow %s"
                    % (where, " -> ".join(stack), mesh.add_rest_position_attribute, mesh.visible_shadow))
    return list(mesh.modifiers)


def scene_state(scene):
    """After a removal: the scene's cloud properties go once no cloud copy is left. Returns the names removed."""
    import bpy
    from .. import volume_cloud_scene
    if any(handles(m.get("ww_master")) for m in bpy.data.materials):
        return []
    return volume_cloud_scene.drop(scene)
