"""Shadow proxies for the map's foliage: cheap stand-ins that cast the foliage's shadows.

See-through foliage shadows cost much render time: every shadow ray runs the foliage's whole material. A shadow proxy
is a copy of a foliage point object that the camera never sees. It shares the point data and has the same geometry-node
modifiers with the same values (culling, wind, push, levels of detail), so it stands exactly where the foliage stands
and moves with it. It instances copies of the foliage meshes whose leaves wear a cut-out material: a copy of the
foliage's own material reduced to the part that shapes the leaf (a row's `map.shadow_proxy` names that output), with
no lighting. The visible foliage then casts no shadow itself.

Three kinds, each with its own setting: bush (Bush Casts Shadows), grass (Grass Casts Shadows) and other foliage
(Foliage Casts Shadows). A material's kind is its row's `map.shadow_proxy.kind`, found through the template the
material was made from. Modes per kind:
* Proxy: the proxies cast, the visible foliage does not;
* Full Material: the visible foliage casts as imported, the proxies are hidden;
* Off: nothing of the kind casts.

Proxies are made the first time a kind is set to Proxy (or at import while it is), then kept: switching modes only
changes flags. Remove deletes a kind's proxies and sets it to Full Material.

A proxy point object keeps its source's marks, so every step of the add-on that writes the foliage's point objects
(wind, culling, the render step) writes the proxy as well; `match` copies the source's modifier values over, for
values changed by hand.
"""

import bpy

from ..core import modifiers
from . import map_instancing, map_meshes

KEY = "shadow_proxy"                    # a row's `map` key: {"kind": ..., "socket": [node, output]}
PROXY_TAG = "ww_map_shadow_proxy"       # on a proxy point object: the name of its source point object
KIND_TAG = "ww_map_shadow_proxy_kind"   # on a proxy point object, mesh collection, part or cut-out material
SOURCE_TAG = "ww_map_shadow_proxy_source"  # on a proxy mesh collection: its source collection's name
PART_TAG = "ww_map_shadow_proxy_part"   # on a proxy collection's object: the source object's name ("" = stand-in)
CUTOUT_TAG = "ww_map_shadow_cutout"     # on a cut-out material: the name of its source material
CAST_TAG = "ww_map_shadow_cast"         # on a visible mesh or point object: its shadow flag as imported
STANDIN_MESH = "WW Shadow Proxy Stand-in"

BUSH = "ww_map_bush_shadows"            # scene settings
FOLIAGE = "ww_map_foliage_shadows"
KINDS = ("bush", "grass", "foliage")
MODES = (("PROXY", "Proxy", "A cheap copy casts the shadows; the visible plants cast none. Fast", 0),
         ("FULL", "Full Material", "The plants cast with their own material, as imported. Slow up close", 1),
         ("OFF", "Off", "No shadows from these plants", 2))

_keys = None


def template_keys():
    """{template name: the row's shadow_proxy block} for every row with one (its template and switch templates)."""
    global _keys
    if _keys is None:
        from . import map_scene_materials
        _keys = {}
        for _name, row in map_scene_materials.rows().values():
            block = (row.get("map") or {}).get(KEY)
            if not block:
                continue
            templates = {row.get("template")} | set(((row.get("map") or {}).get("switch_templates") or {}).values())
            for template in templates - {None}:
                _keys[template] = block
    return _keys


def material_kind(material):
    from . import map_scene_materials
    if material is None or material.get(CUTOUT_TAG) is not None:
        return None
    block = template_keys().get(material.get(map_scene_materials.TEMPLATE_TAG))
    return block.get("kind") if block else None


def object_kind(obj):
    """The kind of a mesh object's first foliage material, or None."""
    if obj.type != "MESH" or obj.get(PART_TAG) is not None:
        return None
    return next((k for k in (material_kind(s.material) for s in obj.material_slots) if k), None)


def mode(scene, kind):
    if kind == "grass":
        from . import map_grass
        value = getattr(scene, map_grass.SHADOWS, "PROXY")
        return value if value in ("PROXY", "OFF") else "FULL"
    return getattr(scene, BUSH if kind == "bush" else FOLIAGE, "PROXY")


def is_proxy(obj):
    return obj.get(PROXY_TAG) is not None


def proxies(scene, kind=None):
    return [o for o in scene.objects if is_proxy(o) and (kind is None or o.get(KIND_TAG) == kind)]


def meshes_input(obj):
    """(the Meshes collection of the object's map instancer, {modifier: identifier}) or (None, {})."""
    found, ids = None, {}
    for name in (map_instancing.MODIFIER, map_instancing.RENDER_MODIFIER):
        modifier = obj.modifiers.get(name)
        if modifier is None or modifier.node_group is None:
            continue
        identifier = modifiers.input_identifiers(modifier.node_group).get("Meshes")
        if identifier is None:
            continue
        ids[modifier] = identifier
        found = found or modifiers.get_input(modifier, identifier)
    return found, ids


def used_positions(obj):
    """The mesh positions the points instance, with their lighter levels."""
    mesh = obj.data
    count = len(mesh.vertices)
    index = mesh.attributes.get("mesh_index")
    if index is None or not count:
        return set()
    values = [0] * count
    index.data.foreach_get("value", values)
    levels = [1] * count
    lods = mesh.attributes.get("lod_count")
    if lods is not None:
        lods.data.foreach_get("value", levels)
    used = set()
    for first, n in set(zip(values, levels)):
        used.update(range(first, first + max(int(n), 1)))
    return used


def point_kinds(obj):
    """{kind} of the foliage meshes a point object instances."""
    collection, _ids = meshes_input(obj)
    if collection is None:
        return set()
    ordered = map_meshes.natural_sorted(collection.objects)
    kinds = set()
    for n in used_positions(obj):
        if n < len(ordered):
            kind = object_kind(ordered[n])
            if kind:
                kinds.add(kind)
    return kinds


def source_points(scene):
    """The scene's map point objects that are not proxies."""
    return [o for o in scene.objects if o.type == "MESH" and not is_proxy(o) and o.modifiers.get(
        map_instancing.MODIFIER) is not None]


# ------------------------------------------------------------------------------------------------- building

def cutout(material, block):
    """The cut-out copy of `material`: its own leaf shape (the block's socket), no lighting. Made once."""
    from . import map_scene_materials
    found = next((m for m in bpy.data.materials if m.get(CUTOUT_TAG) == material.name), None)
    if found is not None:
        return found
    if material.get(map_scene_materials.NO_SHADOW):
        return None                             # casts nothing anyway (far grass levels)
    node_name, output_name = (block.get("socket") or (None, None))[:2]
    node = material.node_tree.nodes.get(node_name) if material.node_tree else None
    socket = node.outputs.get(output_name) if node is not None else None
    if socket is None:
        return None
    copy = material.copy()
    copy.name = material.name + " Shadow"
    copy[CUTOUT_TAG] = material.name
    copy[KIND_TAG] = block.get("kind")
    tree = copy.node_tree
    outputs = [n for n in tree.nodes if n.type == "OUTPUT_MATERIAL"]
    output = next((n for n in outputs if n.is_active_output), outputs[0] if outputs else None)
    if output is None:
        bpy.data.materials.remove(copy)
        return None
    clear = tree.nodes.new("ShaderNodeBsdfTransparent")
    dark = tree.nodes.new("ShaderNodeEmission")
    dark.inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)
    dark.inputs["Strength"].default_value = 0.0
    mix = tree.nodes.new("ShaderNodeMixShader")
    clear.name, dark.name, mix.name = "Shadow Clear", "Shadow Dark", "Shadow Cut-Out"
    x, y = output.location
    clear.location, dark.location, mix.location = (x - 400, y - 300), (x - 400, y - 450), (x - 200, y - 300)
    tree.links.new(tree.nodes[node_name].outputs[output_name], mix.inputs["Fac"])
    tree.links.new(clear.outputs["BSDF"], mix.inputs[1])
    tree.links.new(dark.outputs["Emission"], mix.inputs[2])
    tree.links.new(mix.outputs["Shader"], output.inputs["Surface"])
    for name in ("Volume",):
        for link in list(output.inputs[name].links):
            tree.links.remove(link)
    # see-through shadows keep the leaf shape; materials made to cast solid shadows (far foliage) stay solid, and the
    # far grass cards that turn see-through while their grass casts are see-through here (the proxy always casts)
    copy.use_transparent_shadow = material.use_transparent_shadow or bool(material.get(map_scene_materials.SHADOW_FOLLOWS))
    for name in (map_scene_materials.SHADOW_FOLLOWS,):
        if name in copy:
            del copy[name]
    return copy


def _standin_mesh():
    mesh = bpy.data.meshes.get(STANDIN_MESH)
    if mesh is None or mesh.get(KIND_TAG) is None:
        mesh = bpy.data.meshes.new(STANDIN_MESH)
        mesh[KIND_TAG] = ""
    return mesh


def proxy_meshes(source, kind):
    """The proxy mesh collection of `source` for `kind`: per position, a shadow copy of a mesh of the kind (its own
    mesh data, its leaves in cut-out materials) or an empty stand-in. Made once."""
    found = next((c for c in bpy.data.collections if c.get(SOURCE_TAG) == source.name and c.get(KIND_TAG) == kind),
                 None)
    if found is not None:
        return found
    collection = bpy.data.collections.new("%s Shadow %s" % (source.name, kind.title()))
    collection[SOURCE_TAG] = source.name
    collection[KIND_TAG] = kind
    ordered = map_meshes.natural_sorted(source.objects)
    width = len(str(len(ordered)))
    keys = template_keys()
    from . import map_scene_materials
    for n, obj in enumerate(ordered):
        name = "%s %0*d" % (collection.name, width, n)
        if object_kind(obj) == kind:
            part = obj.copy()
            part.data = obj.data.copy()
            part.name = name
            part[PART_TAG] = obj.name
            for i, slot in enumerate(part.material_slots):
                material = slot.material
                if material_kind(material) != kind:
                    continue
                replacement = cutout(material, keys.get(material.get(map_scene_materials.TEMPLATE_TAG)) or {})
                if replacement is None:
                    continue
                if slot.link == "OBJECT":
                    slot.material = replacement
                else:
                    part.data.materials[i] = replacement
        else:
            part = bpy.data.objects.new(name, _standin_mesh())
            part[PART_TAG] = ""
            part.visible_shadow = False
        part[KIND_TAG] = kind
        part.visible_camera = False
        collection.objects.link(part)
    return collection


def match(source, proxy):
    """Give `proxy` the modifiers of `source` with the same values (its own mesh collection kept). Returns the number
    of values changed."""
    changed = 0
    _collection, ids = meshes_input(proxy)
    kept = {m.name: i for m, i in ids.items()}
    for modifier in source.modifiers:
        target = proxy.modifiers.get(modifier.name)
        if target is None:
            target = proxy.modifiers.new(modifier.name, modifier.type)
            changed += 1
        if modifier.type != "NODES":
            continue
        if target.node_group is not modifier.node_group:
            target.node_group = modifier.node_group
            changed += 1
        for flag in ("show_viewport", "show_render"):
            if getattr(target, flag) != getattr(modifier, flag):
                setattr(target, flag, getattr(modifier, flag))
                changed += 1
        if modifier.node_group is None:
            continue
        for identifier in modifiers.input_identifiers(modifier.node_group).values():
            if kept.get(modifier.name) == identifier:
                continue
            try:                                # inputs without a value (geometry) are skipped
                want = modifiers.get_input(modifier, identifier)
                if modifiers.get_input(target, identifier) != want:
                    modifiers.set_input(target, identifier, want)
                    changed += 1
            except (TypeError, AttributeError, ValueError):
                pass
    for modifier in [m for m in proxy.modifiers if source.modifiers.get(m.name) is None]:
        modifiers.remove(proxy, modifier)
        changed += 1
    return changed


def proxy_of(source, kind):
    """A new proxy point object of `source` for `kind`."""
    collection, ids = meshes_input(source)
    proxy = source.copy()                       # the point data is shared; the modifiers come with their values
    proxy.name = "%s Shadow %s" % (source.name, kind.title())
    proxy[PROXY_TAG] = source.name
    proxy[KIND_TAG] = kind
    for target in source.users_collection:
        target.objects.link(proxy)
    meshes = proxy_meshes(collection, kind)
    for modifier, identifier in ids.items():
        modifiers.set_input(proxy.modifiers[modifier.name], identifier, meshes)
    proxy.visible_camera = False
    return proxy


# ------------------------------------------------------------------------------------------------- flags

def _remember(obj):
    if CAST_TAG not in obj:
        obj[CAST_TAG] = bool(obj.visible_shadow)
    return bool(obj[CAST_TAG])


def _set(obj, shadow):
    if obj.visible_shadow != shadow:
        obj.visible_shadow = shadow
        return 1
    return 0


def apply(scene):
    """Every kind's flags from its setting; proxies made where a kind is set to Proxy. Grass point objects' mesh
    copies are set by the grass setting itself (`map_grass`). Returns {kind: objects changed}."""
    from . import map_grass, map_grass_wind
    modes = {kind: mode(scene, kind) for kind in KINDS}
    changed = dict.fromkeys(KINDS, 0)
    # the visible meshes of bush and other foliage (grass copies follow the grass setting)
    for obj in bpy.data.objects:
        kind = object_kind(obj)
        if kind in ("bush", "foliage"):
            cast = _remember(obj)
            changed[kind] += _set(obj, cast and modes[kind] == "FULL")
    # point objects: proxies, and the moved geometry of wind objects
    made = {(o.get(PROXY_TAG), o.get(KIND_TAG)): o for o in proxies(scene)}
    for source in source_points(scene):
        kinds = point_kinds(source)
        if not kinds:
            continue
        if source.get(map_grass_wind.TAG) is not None or source.get(map_grass.GRASS_TAG):
            kind = sorted(kinds)[0]
            cast = _remember(source)
            changed[kind] += _set(source, cast and modes[kind] == "FULL")
        for kind in kinds:
            existing = made.get((source.name, kind))
            if existing is None and modes[kind] != "PROXY":
                continue
            proxy = existing or proxy_of(source, kind)
            changed[kind] += match(source, proxy) if existing is not None else 1
            on = modes[kind] == "PROXY"
            cast = bool(source.get(map_grass.GAME_CAST, True)) if kind == "grass" else True
            changed[kind] += _set(proxy, on and cast)
            meshes, _ids = meshes_input(proxy)
            for part in meshes.objects if meshes is not None else ():
                if part.get(PART_TAG):
                    origin = bpy.data.objects.get(part[PART_TAG])
                    imported = (bool(origin.get(CAST_TAG, origin.visible_shadow)) if origin is not None else True) \
                        if kind != "grass" else cast
                    changed[kind] += _set(part, on and imported)
    return changed


def match_all(scene):
    """Copy every source's modifier values to its proxies. Returns the number of values changed."""
    total = 0
    for proxy in proxies(scene):
        source = bpy.data.objects.get(proxy[PROXY_TAG])
        if source is not None:
            total += match(source, proxy)
    return total


def drop_for(source_name):
    """Delete the proxy mesh collections made from the source collection `source_name`, with their parts and the
    mesh copies nothing else uses: a rebuilt source of the same name must not find the old proxies. Returns the
    number of collections removed."""
    going = [c for c in bpy.data.collections if c.get(SOURCE_TAG) == source_name]
    for collection in going:
        for part in list(collection.objects):
            data = part.data
            bpy.data.objects.remove(part)
            if data is not None and data.users == 0 and data.name != STANDIN_MESH:
                bpy.data.meshes.remove(data)
        bpy.data.collections.remove(collection)
    for material in [m for m in bpy.data.materials if m.get(CUTOUT_TAG) is not None and m.users == 0]:
        bpy.data.materials.remove(material)
    return len(going)


def remove(scene, kind):
    """Delete a kind's proxies, their meshes and cut-out materials; the kind is set to Full Material. Returns the
    number of proxy point objects removed."""
    removed = 0
    for proxy in proxies(scene, kind):
        bpy.data.objects.remove(proxy)
        removed += 1
    for collection in [c for c in bpy.data.collections if c.get(SOURCE_TAG) is not None and c.get(KIND_TAG) == kind]:
        for part in list(collection.objects):
            data = part.data
            bpy.data.objects.remove(part)
            if data is not None and data.users == 0:
                bpy.data.meshes.remove(data)
        bpy.data.collections.remove(collection)
    for material in [m for m in bpy.data.materials if m.get(CUTOUT_TAG) is not None and m.get(KIND_TAG) == kind]:
        if material.users == 0:
            bpy.data.materials.remove(material)
    standin = bpy.data.meshes.get(STANDIN_MESH)
    if standin is not None and standin.users == 0:
        bpy.data.meshes.remove(standin)
    if kind == "grass":
        from . import map_grass
        setattr(scene, map_grass.SHADOWS, "GAME")
    else:
        setattr(scene, BUSH if kind == "bush" else FOLIAGE, "FULL")
    return removed


def _changed(self, context):
    from . import map_grass
    map_grass.apply(self)


def register():
    setattr(bpy.types.Scene, BUSH, bpy.props.EnumProperty(
        name="Bush Casts Shadows", items=MODES, default="PROXY", update=_changed,
        description="How the map's bushes cast shadows. Blender-side control"))
    setattr(bpy.types.Scene, FOLIAGE, bpy.props.EnumProperty(
        name="Foliage Casts Shadows", items=MODES, default="PROXY", update=_changed,
        description="How the map's other foliage casts shadows. Blender-side control"))


def unregister():
    for name in (BUSH, FOLIAGE):
        if hasattr(bpy.types.Scene, name):
            delattr(bpy.types.Scene, name)

