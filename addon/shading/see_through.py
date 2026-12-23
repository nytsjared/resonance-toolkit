"""The eyes and brows seen through the hair in front of them.

For every part with a see-through mask (the face and the eyes) a copy is made that is moved toward the scene camera along
each point's own line of sight, drawn blended, and shown only where the mask says so, only where the hair in front lets it
through, and only where nothing nearer hides it. The copy's geometry-node modifier reads the source part live, so a pose,
a shape key or a state keeps the copy in step; its material is built once from the part's material at setup.

What is built, per character:
  `<Char>_SeeThrough`          (inside `<Char>`)   the copies
  `<Char>_SeeThroughCasters`   (inside `WW_SeeThroughParts`)   the gate, lid and bangs casters and the face-shadow caster copy
and, once per scene, four point lamps that follow the scene camera (`WW_SeeThroughLamps`) and read the casters' shadows:
blue over green tells the copy's material how much of the hair in front lets it through.

The push distance is measured once at setup (`bake_push`) and stored on the character's collection; Rebuild See-Through
uses the stored value. A row in `data/see_through.json` gives a model its own route (one copy with a constant push and a
body gate instead of the lamps).
"""

import json
import math
from pathlib import Path

import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from ..core import modifiers, multi, naming
from . import routing

OPACITY = "ww_see_through_opacity"      # scene property the copies read (view-layer attribute)
OPACITY_DEFAULT = 0.5
ROLE = "ww_see_through"                  # on a helper object: what it is
SOURCE = "ww_see_through_source"         # on a helper object: the part it copies (an object pointer)
COPY_OF = "ww_see_through_copy"          # on a part's material: its see-through copy material (a material pointer)
OWNER = "ww_see_through_owner"           # on a helper material: the character it belongs to
PUSH_PROPERTY = "ww_see_through_push"    # on `<Char>`: how far the copies are moved (metres)
SKIP_PROPERTY = "ww_see_through_skip"    # on `<Char>`: parts left out at setup, comma separated
LAMP = "ww_see_through_lamp"             # on a lamp: its role
SOLID_HIDE = "ww_solid_hide"             # on every helper: not drawn in Solid view (see solid_view)
KEEP_ATTRIBUTE = "ww_see_through_keep"   # face attribute on a part: the faces the mask marks
KEEP_IMAGE = "ww_see_through_keep_mask"   # on the part's mesh: the mask picture that attribute was baked from
GATE_ATTRIBUTE = "ww_see_through_gate"   # point attribute on a body-gated copy
FRONT_LAYER = "Complete"
PARTS = "WW_SeeThroughParts"
LAMPS = "WW_SeeThroughLamps"
SOLID_CASTER = "WW_SeeThroughSolidCaster"
DATA = Path(__file__).resolve().parents[1] / "data" / "see_through.json"

COPY_GROUP, PUSH_GROUP, BODY_GROUP = "GN_SeeThroughCopy", "GN_SeeThroughCasterPush", "GN_SeeThroughBodyGate"
SHADER_GROUPS = ("NG_SeeThroughFade", "NG_SeeThroughLampGate", "NG_SeeThroughBangsGate", "NG_SeeThroughShadowOnly")
GROUPS = (COPY_GROUP, PUSH_GROUP, BODY_GROUP) + SHADER_GROUPS
COPY_MODIFIER, PUSH_MODIFIER, BODY_MODIFIER = "SeeThroughCopy", "SeeThroughPush", "SeeThroughBodyGate"

# Roles of the helper objects.
COPY, BODY_COPY, GATE, LID, BANGS, FS_COPY = "copy", "copy_body_gate", "gate", "lid", "bangs", "fs_copy"
COPIES = (COPY, BODY_COPY)
CASTERS = (GATE, LID, BANGS, FS_COPY)

# The link-only sets: name -> roles that belong in it.
RECEIVERS = "WW_SeeThroughReceivers"
GATE_CASTERS = "WW_SeeThroughGateCasters"
BANGS_CASTERS = "WW_SeeThroughBangsCasters"
SHADOW_CASTERS = "WW_SeeThroughShadowCasters"
SETS = {RECEIVERS: (COPY,), GATE_CASTERS: (GATE, LID), BANGS_CASTERS: (BANGS,), SHADOW_CASTERS: (FS_COPY,)}

# role, name, colour, energy factor, shadow, blocker set
LAMP_ROWS = (("gate", "WW_SeeThrough_Gate", (0.0, 0.0, 1.0), 0.5, True, GATE_CASTERS),
             ("bangs", "WW_SeeThrough_Bangs", (0.0, 0.0, 1.0), 1.0, True, BANGS_CASTERS),
             ("shadow", "WW_SeeThrough_Shadow", (1.0, 0.0, 0.0), 1.0, True, SHADOW_CASTERS),
             ("ref", "WW_SeeThrough_Ref", (0.0, 1.0, 0.0), 1.0, False, SHADOW_CASTERS))
LAMP_COPIED = ("shadow_soft_size", "use_shadow_jitter", "shadow_filter_radius", "shadow_maximum_resolution",
               "diffuse_factor", "specular_factor", "transmission_factor", "volume_factor")

# How the camera views of the push bake are said in a report line.
VIEWS = (("the front", 0.0, 0.0, 1.0), ("30 degrees to the left", 30.0, 0.0, 1.0),
         ("30 degrees to the right", -30.0, 0.0, 1.0), ("above", 0.0, 20.0, 1.0),
         ("below", 0.0, -15.0, 1.0), ("close up", 0.0, 0.0, 0.5))
VIEW_DISTANCE = 3.3                      # camera distance as a multiple of the head size
FACING_LIMIT = 0.1
BAKE_MARGIN = 0.002
TRIM_THRESHOLD, TRIM_GROW = 0.9, 2
BLOCKER_MARGIN = 0.010
LAMP_NAMES = {row[0]: row[1] for row in LAMP_ROWS}


# ---------------------------------------------------------------------- small helpers

def say(report, message):
    if report is not None:
        report.note("see-through: " + message)


def warn(report, message, category="setup"):
    if report is not None:
        report.warn(category, "see-through: " + message)


def role_of(obj):
    return obj.get(ROLE) if obj is not None else None


def is_helper(obj):
    """True for an object this module made (a copy, a caster, a lamp): add-on loops over a character's objects skip it."""
    return obj is not None and (bool(obj.get(ROLE)) or bool(obj.get(LAMP)))


def character_of(armature):
    return (armature.get(multi.CHARACTER_PROPERTY) if armature is not None else None) or (armature.name if armature else "")


def helpers(character=None, roles=None):
    """Every helper object of the file (of one character, of some roles)."""
    return [o for o in bpy.data.objects if o.get(ROLE) and (character is None or o.get("ww_character") == character)
            and (roles is None or o.get(ROLE) in roles)]


def copies_of(armature):
    """The see-through copies of the character whose armature this is."""
    if armature is None:
        return []
    return [o for o in helpers(character_of(armature), COPIES) if o.type == "MESH"]


def copy_materials(armature):
    """The materials on the character's copies (they take the same face-look writes as the real face and eye)."""
    found = []
    for obj in copies_of(armature):
        for slot in obj.material_slots:
            if slot.material is not None and slot.material not in found:
                found.append(slot.material)
        material = _material_input(obj)
        if material is not None and material not in found:
            found.append(material)
    return found


def _material_input(obj):
    md = obj.modifiers.get(COPY_MODIFIER)
    if md is None or md.node_group is None:
        return None
    ident = modifiers.input_identifiers(md.node_group).get("Material")
    value = modifiers.get_input(md, ident) if ident else None
    return value if isinstance(value, bpy.types.Material) else None


def fit(name, suffix=""):
    """`name` + `suffix` as a 63-byte Blender name: the base is cut, the suffix kept."""
    tail = suffix.encode("utf-8")
    base = name.encode("utf-8")[:63 - len(tail)].decode("utf-8", "ignore")
    return base + suffix


def scene_of(armature):
    return next((s for s in bpy.data.scenes if armature.name in s.objects), None) or bpy.context.scene


def rows():
    try:
        with open(DATA, encoding="utf-8") as handle:
            return json.load(handle).get("routes", {})
    except (OSError, ValueError):
        return {}


def row_for(model_path):
    """The per-model route row (model stem, or a parent folder's name), or None."""
    if model_path is None:
        return None
    path = Path(str(model_path))
    names = [path.stem] + [p.name for p in path.parents]
    table = rows()
    return next((table[n] for n in names if n in table), None)


# ---------------------------------------------------------------------- the node groups

def groups_from_compendium(shader_blend, compendium_blend, report):
    """{name: group} of the seven groups, appended from the compendium when the file lacks them; None (one warning) when
    one is missing."""
    from . import effect_compendium
    found = {}
    missing = []
    for name in GROUPS:
        group = next((g for g in bpy.data.node_groups if naming.strip_suffix(g.name) == name), None)
        if group is not None:
            found[name] = group
        else:
            missing.append(name)
    if missing:
        path = effect_compendium.compendium_path(shader_blend, compendium_blend)
        if path is None:
            warn(report, "the compendium was not found, nothing built")
            return None
        found.update(multi.append_groups(path, missing, report))
        multi.keep(found.values())
    lacking = [n for n in GROUPS if n not in found]
    if lacking:
        warn(report, "the compendium is missing %s, nothing built" % ", ".join(lacking))
        return None
    for name in (COPY_GROUP, PUSH_GROUP, BODY_GROUP):
        if not found[name].is_modifier:
            found[name].is_modifier = True
    return found


def _ids(group):
    return modifiers.input_identifiers(group)


def write_inputs(md, values):
    """Write modifier inputs by name (every one, also those equal to the default). Returns the names the group lacks."""
    ids = _ids(md.node_group)
    lacking = []
    for key, value in values.items():
        if key in ids:
            modifiers.set_input(md, ids[key], value)
        else:
            lacking.append(key)
    return lacking


# ---------------------------------------------------------------------- which parts

def first_material(obj):
    return obj.material_slots[0].material if obj is not None and obj.type == "MESH" and obj.material_slots else None


def mask_image(material):
    """The part's see-through mask image: the node's, else the one a state parked on the material."""
    if material is None or material.node_tree is None:
        return None
    node = material.node_tree.nodes.get(routing.HET_NODE)
    if node is not None and getattr(node, "image", None) is not None:
        return node.image
    parked = material.get("ww_het_image")
    return parked if isinstance(parked, bpy.types.Image) else None


def source_name(material):
    """The game material a character material was made from (its own name is the shader's), else its own name."""
    if material is None:
        return ""
    from . import materials
    return naming.strip_suffix(material.get(materials.SOURCE_PROPERTY) or material.name)


def part_of_object(obj):
    """`Face`, `Body` ...: the part name of the object's first material."""
    return routing.part_of(source_name(first_material(obj)))


def source_kind(obj):
    material = first_material(obj)
    return routing.part_kind(source_name(material)) if material is not None else ""


def is_translucent(ctx, obj):
    if ctx is None:
        return False
    key = next((k for k, v in (getattr(ctx, "parts", None) or {}).items() if v is obj), None)
    material_json = (getattr(ctx, "json", None) or {}).get(key)
    if material_json is None:
        return False
    from ..core import json_read
    return json_read.base_property(material_json, "BlendMode") == "BLEND_Translucent"


def pick_sources(objects, bangs, ctx=None, report=None):
    """The parts that get a copy: slot 0 holds a see-through mask image; not empty, not translucent, not the bangs."""
    from . import materials
    found, skipped = [], []
    for obj in objects:
        if obj.type != "MESH" or is_helper(obj) or obj is bangs:
            continue
        material = first_material(obj)
        if material is None or mask_image(material) is None:
            continue
        if obj.get(materials.EMPTY_PROPERTY):
            skipped.append("%s (on the empty material)" % obj.name)
            continue
        if is_translucent(ctx, obj):
            skipped.append("%s (translucent)" % obj.name)
            continue
        found.append(obj)
    for text in skipped:
        say(report, "%s skipped" % text)
    return found, [t.split(" (")[0] for t in skipped]


def character_meshes(armature):
    return [o for o in armature.children_recursive if o.type == "MESH" and not is_helper(o)]


def find_bangs(armature):
    """The character's object in the shared `Bangs` collection."""
    for obj in character_meshes(armature):
        if any(naming.strip_suffix(c.name) == "Bangs" for c in obj.users_collection):
            return obj
    return None


# ---------------------------------------------------------------------- the push bake

def head_frame(sources, hair):
    """(centre, size, forward) of the head from the sources' and the hair's world vertices."""
    points = [p for obj in sources for p in world_points(obj)]
    low = Vector((min(p.x for p in points), min(p.y for p in points), min(p.z for p in points)))
    high = Vector((max(p.x for p in points), max(p.y for p in points), max(p.z for p in points)))
    centre, size = (low + high) / 2.0, max(high - low)
    faces = [o for o in sources if source_kind(o) == "Face"] or sources
    face_mean = _mean([p for obj in faces for p in world_points(obj)])
    hair_mean = _mean(world_points(hair)) if hair is not None else centre
    forward = Vector((face_mean.x - hair_mean.x, face_mean.y - hair_mean.y, 0.0))
    forward = forward.normalized() if forward.length > 1e-6 else Vector((0.0, -1.0, 0.0))
    return centre, size, forward


def _mean(points):
    total = Vector()
    for p in points:
        total += p
    return total / max(len(points), 1)


def evaluated_mesh(obj, depsgraph):
    """(world vertices, world vertex normals, polygons as index tuples, world polygon normals, edges, material slot of
    each polygon) of the evaluated mesh."""
    try:
        source = obj.evaluated_get(depsgraph)
        mesh = source.to_mesh()
    except (ValueError, RuntimeError):         # not in the depsgraph (hidden): its own mesh
        source = obj
        mesh = obj.to_mesh()
    try:
        world = source.matrix_world.copy()
        normal_matrix = world.to_3x3().inverted_safe().transposed()
        vertices = [world @ v.co for v in mesh.vertices]
        vertex_normals = [(normal_matrix @ v.normal).normalized() for v in mesh.vertices]
        polygons = [tuple(p.vertices) for p in mesh.polygons]
        polygon_normals = [(normal_matrix @ p.normal).normalized() for p in mesh.polygons]
        edges = [tuple(e.vertices) for e in mesh.edges]
        slots = [p.material_index for p in mesh.polygons]
    finally:
        source.to_mesh_clear()
    return vertices, vertex_normals, polygons, polygon_normals, edges, slots


def world_points(obj):
    return [obj.matrix_world @ v.co for v in obj.data.vertices]


def sample_points(parts):
    """The points a one-level subdivision of the sources would have: vertices, edge middles, face centres."""
    points = []
    for vertices, _vn, polygons, _pn, edges, _slots in parts:
        points.extend(vertices)
        for a, b in edges:
            points.append((vertices[a] + vertices[b]) / 2.0)
        for polygon in polygons:
            points.append(_mean([vertices[i] for i in polygon]))
    return points


def bvh_of(parts, first_slot_only=False):
    """One tree over the parts' faces; with `first_slot_only` only the faces of material slot 0 (the outline shell of a
    part with outlines lives in another slot)."""
    vertices, polygons = [], []
    for part_vertices, _n, part_polygons, _pn, _e, slots in parts:
        base = len(vertices)
        vertices.extend(part_vertices)
        polygons.extend(tuple(base + i for i in p) for p, slot in zip(part_polygons, slots) if slot == 0 or not first_slot_only)
    return BVHTree.FromPolygons(vertices, polygons) if polygons else None


def bake_push(armature, sources, bangs, hair, others, depsgraph=None):
    """How far a copy has to move toward the camera to clear the bangs from every one of six views.

    Returns (distance, view, per view) or None when no point of a source lies behind the bangs from any view. The rest
    pose is used for the measurement and restored."""
    data = armature.data if armature is not None and armature.type == "ARMATURE" else None
    pose = data.pose_position if data is not None else None
    try:
        if data is not None and pose != "REST":
            data.pose_position = "REST"
            bpy.context.view_layer.update()
        depsgraph = depsgraph or bpy.context.evaluated_depsgraph_get()
        centre, size, forward = head_frame(sources, hair or bangs)
        points = sample_points([evaluated_mesh(o, depsgraph) for o in sources])
        bangs_bvh = bvh_of([evaluated_mesh(bangs, depsgraph)], True)
        others_bvh = bvh_of([evaluated_mesh(o, depsgraph) for o in others])
    finally:
        if data is not None and pose != "REST":
            data.pose_position = pose
            bpy.context.view_layer.update()
    if bangs_bvh is None or not points:
        return None
    up = Vector((0.0, 0.0, 1.0))
    right = forward.cross(up).normalized()
    per_view, best, best_view = {}, 0.0, ""
    for label, yaw, pitch, factor in VIEWS:
        y, p = math.radians(yaw), math.radians(pitch)
        camera = centre + VIEW_DISTANCE * size * factor * (forward * math.cos(p) * math.cos(y)
                                                          + right * math.cos(p) * math.sin(y) + up * math.sin(p))
        worst = 0.0
        for point in points:
            to_camera = camera - point
            distance = to_camera.length
            if distance < 1e-9:
                continue
            direction = -to_camera / distance
            hit, hit_normal, _i, t = bangs_bvh.ray_cast(camera, direction, distance)
            if hit is None or t >= distance or not hit_normal.dot(direction) < -FACING_LIMIT:
                continue
            if others_bvh is not None:
                # Only the nearest hit on the character's other meshes counts: it blocks when it lies between the
                # bangs and the point; a mesh in front of the bangs hides what is behind it from the test.
                first = others_bvh.ray_cast(camera, direction, distance)
                if first[0] is not None and t + 1e-4 < first[3] < distance - 1e-4:
                    continue
            worst = max(worst, distance - t)
        per_view[label] = worst
        if worst > best:
            best, best_view = worst, label
    if best <= 0.0:
        return None
    return best + BAKE_MARGIN, best_view, per_view


# ---------------------------------------------------------------------- the trim bake

def uv_layer_name(obj, material):
    """The UV map the mask image reads: a UV Map node feeding its Vector, else the render-active layer."""
    node = material.node_tree.nodes.get(routing.HET_NODE)
    socket = node.inputs["Vector"] if node is not None else None
    hops = 0
    while socket is not None and socket.is_linked and hops < 10:
        origin = socket.links[0].from_node
        if origin.bl_idname == "ShaderNodeUVMap":
            return origin.uv_map or None
        if origin.bl_idname == "NodeReroute":
            socket, hops = origin.inputs[0], hops + 1
            continue
        return None
    return next((layer.name for layer in obj.data.uv_layers if layer.active_render), None)


def bake_keep(obj, material):
    """Write the face attribute that marks the faces whose texture lies on the mask. Returns (kept, faces); a part
    with no usable mask or UV map keeps every face."""
    import numpy as np
    mesh = obj.data
    count = len(mesh.polygons)
    keep = np.ones(count, np.float32)
    image = mask_image(material)
    layer = uv_layer_name(obj, material) if image is not None else None
    if image is not None and layer is not None and image.size[0] > 0:
        node = material.node_tree.nodes.get(routing.HET_NODE)
        width, height = image.size
        pixels = np.empty(width * height * 4, np.float32)
        image.pixels.foreach_get(pixels)
        pixels = pixels.reshape(height, width, 4)[..., :3]
        lum = pixels @ np.array([0.2126, 0.7152, 0.0722], np.float32)
        on = (lum > TRIM_THRESHOLD) | (pixels.mean(-1) > TRIM_THRESHOLD)
        grown = _grow(on, TRIM_GROW)
        uv = np.empty(len(mesh.loops) * 2, np.float32)
        try:
            mesh.attributes[layer].data.foreach_get("vector", uv)
        except (KeyError, RuntimeError, TypeError):
            mesh.uv_layers[layer].uv.foreach_get("vector", uv)
        keep = _raster(mesh, uv.reshape(-1, 2), grown, getattr(node, "extension", "REPEAT"))
    existing = mesh.attributes.get(KEEP_ATTRIBUTE)
    if existing is not None:
        mesh.attributes.remove(existing)
    attribute = mesh.attributes.new(KEEP_ATTRIBUTE, "FLOAT", "FACE")
    attribute.data.foreach_set("value", keep)
    mesh[KEEP_IMAGE] = image.name if image is not None else ""
    mesh.update()                            # the values were written without a depsgraph tag: evaluated copies of the part must see them
    obj.update_tag()
    return int(keep.sum()), count


def _grow(mask, n):
    import numpy as np
    h, w = mask.shape
    padded = np.pad(mask, n, mode="constant", constant_values=False)
    out = np.zeros_like(mask)
    for dy in range(2 * n + 1):
        for dx in range(2 * n + 1):
            out |= padded[dy:dy + h, dx:dx + w]
    return out


def _raster(mesh, uv, on, extension):
    """1.0 for every face with a lit texel under one of its UV triangles, corners, edge middles or centre."""
    import numpy as np
    h, w = on.shape
    count = len(mesh.polygons)
    starts = np.empty(count, np.int32)
    mesh.polygons.foreach_get("loop_start", starts)
    ends = np.append(starts[1:], len(mesh.loops)).astype(np.int32)
    keep = np.zeros(count, np.float32)

    def look(ix, iy):
        if extension == "REPEAT":
            return on[iy % h, ix % w]
        if extension == "EXTEND":
            return on[np.clip(iy, 0, h - 1), np.clip(ix, 0, w - 1)]
        inside = (ix >= 0) & (ix < w) & (iy >= 0) & (iy < h)
        out = np.zeros(ix.shape, bool)
        out[inside] = on[iy[inside], ix[inside]]
        return out

    for p in range(count):
        c = uv[starts[p]:ends[p]]
        xs, ys = c[:, 0].astype(np.float64) * w, c[:, 1].astype(np.float64) * h
        px = np.concatenate([xs, [xs.mean()], (xs + np.roll(xs, -1)) / 2])
        py = np.concatenate([ys, [ys.mean()], (ys + np.roll(ys, -1)) / 2])
        if look(np.floor(px).astype(np.int64), np.floor(py).astype(np.int64)).any():
            keep[p] = 1.0
            continue
        for i in range(1, len(xs) - 1):
            ax, ay, bx, by, cx, cy = xs[0], ys[0], xs[i], ys[i], xs[i + 1], ys[i + 1]
            d = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
            if abs(d) < 1e-12:
                continue
            ix = np.arange(int(np.floor(min(ax, bx, cx))), int(np.floor(max(ax, bx, cx))) + 1)
            iy = np.arange(int(np.floor(min(ay, by, cy))), int(np.floor(max(ay, by, cy))) + 1)
            gx, gy = np.meshgrid(ix + 0.5, iy + 0.5)
            l1 = ((by - cy) * (gx - cx) + (cx - bx) * (gy - cy)) / d
            l2 = ((cy - ay) * (gx - cx) + (ax - cx) * (gy - cy)) / d
            inside = (l1 >= -1e-9) & (l2 >= -1e-9) & (1 - l1 - l2 >= -1e-9)
            if inside.any() and look(np.floor(gx[inside]).astype(np.int64), np.floor(gy[inside]).astype(np.int64)).any():
                keep[p] = 1.0
                break
    return keep


# ---------------------------------------------------------------------- materials

def drop_own_properties(material):
    """A copy must not carry the part's own `ww_` keys (the face-shadow receiver mark, the built record, the parked mask)."""
    for key in [k for k in material.keys() if k.startswith("ww_")]:
        del material[key]


def active_output(tree):
    outputs = [n for n in tree.nodes if n.bl_idname == "ShaderNodeOutputMaterial"]
    return next((n for n in outputs if n.is_active_output), outputs[0] if outputs else None)


def _node(tree, idname, name, x, y, frame=None, **props):
    node = tree.nodes.new(idname)
    node.name = node.label = name
    node.location = (x, y)
    for key, value in props.items():
        setattr(node, key, value)
    if frame is not None:
        node.parent = frame
    return node


def _frame(tree, name, label):
    frame = tree.nodes.new("NodeFrame")
    frame.name, frame.label = name, label
    return frame


def build_copy_material(source, groups, owner, body_gate=False):
    """`<material>_SeeThrough`: the material, with its surface mixed with clear by `NG_SeeThroughFade`."""
    material = source.copy()
    material.name = fit(source.name, "_SeeThrough")
    drop_own_properties(material)
    source[COPY_OF] = material               # the part's material points at its copy, so the part gains no extra user
    material[OWNER] = owner
    tree = material.node_tree
    out = active_output(tree)
    if out is None or not out.inputs["Surface"].links:
        bpy.data.materials.remove(material)
        return None
    surface = out.inputs["Surface"].links[0].from_socket
    mask_node = tree.nodes.get(routing.HET_NODE)
    if mask_node is not None and getattr(mask_node, "image", None) is None:
        parked = source.get("ww_het_image")
        if isinstance(parked, bpy.types.Image):
            mask_node.image = parked
    x, y = out.location.x - 700, out.location.y - 500
    frame = _frame(tree, "Frame See Through", "Copy seen through the hair")
    fade = _node(tree, "ShaderNodeGroup", "See-Through Fade", x + 300, y, frame)
    fade.node_tree = groups["NG_SeeThroughFade"]
    fade.inputs["Margin"].default_value = BLOCKER_MARGIN
    if not body_gate and mask_node is not None:
        lamps = _node(tree, "ShaderNodeGroup", "See-Through Lamp Gate", x, y - 200, frame)
        lamps.node_tree = groups["NG_SeeThroughLampGate"]
        tree.links.new(mask_node.outputs["Color"], fade.inputs["Mask"])
        tree.links.new(lamps.outputs["Gate"], fade.inputs["Gate"])
    if body_gate:
        body = _node(tree, "ShaderNodeAttribute", "See-Through Body Gate", x, y - 200, frame,
                     attribute_type="GEOMETRY", attribute_name=GATE_ATTRIBUTE)
        tree.links.new(body.outputs["Fac"], fade.inputs["Body Gate"])
    clear = _node(tree, "ShaderNodeBsdfTransparent", "See-Through Clear", x + 300, y - 200, frame)
    mix = _node(tree, "ShaderNodeMixShader", "See-Through Mix", x + 600, y, frame)
    tree.links.new(fade.outputs["Fade"], mix.inputs["Fac"])
    tree.links.new(clear.outputs["BSDF"], mix.inputs[1])
    tree.links.new(surface, mix.inputs[2])
    tree.links.new(mix.outputs["Shader"], out.inputs["Surface"])
    material.surface_render_method = "BLENDED"
    material.use_transparency_overlap = False
    material.diffuse_color = (material.diffuse_color[0], material.diffuse_color[1], material.diffuse_color[2], 0.0)
    if body_gate:
        material.use_backface_culling = True
    return material


def solid_caster_material(groups):
    """One per file: an emission that only casts shadows."""
    material = bpy.data.materials.get(SOLID_CASTER)
    if material is not None:
        return material
    material = bpy.data.materials.new(SOLID_CASTER)
    material.use_nodes = True
    material.surface_render_method = "DITHERED"
    material.use_transparent_shadow = False
    material.diffuse_color = (0.8, 0.8, 0.8, 0.0)
    tree = material.node_tree
    for node in list(tree.nodes):
        tree.nodes.remove(node)
    frame = _frame(tree, "Frame Shadow Caster", "A surface that only casts shadows")
    out = _node(tree, "ShaderNodeOutputMaterial", "Material Output", 600, 0, frame)
    emission = _node(tree, "ShaderNodeEmission", "Caster Emission", 0, 0, frame)
    only = _node(tree, "ShaderNodeGroup", "Shadow Only", 300, 0, frame)
    only.node_tree = groups["NG_SeeThroughShadowOnly"]
    tree.links.new(emission.outputs["Emission"], only.inputs["Shader"])
    tree.links.new(only.outputs["Shader"], out.inputs["Surface"])
    return material


def bangs_gate_values(material):
    """(main image node, type mask node, UseMainTexA, IsHair) of the bangs material, read now."""
    tree = material.node_tree
    main = tree.nodes.get(routing.MAIN_TEX)
    mask = tree.nodes.get(routing.TYPE_MASK_NODE)
    group = next((n for n in tree.nodes if n.bl_idname == "ShaderNodeGroup" and n.node_tree is not None
                  and naming.strip_suffix(n.node_tree.name) in ("NG_Shader_Character_V1", "NG_Shader_Character_V2")), None)

    def value(name, default):
        socket = group.inputs.get(name) if group is not None else None
        return float(socket.default_value) if socket is not None and hasattr(socket, "default_value") else default
    v2 = group is not None and naming.strip_suffix(group.node_tree.name) == "NG_Shader_Character_V2"
    return main, mask if v2 else None, (value("UseMainTexA", 0.0) if v2 else 0.0), value("IsHair", 1.0)


def _image_copy(tree, source, name, x, y, frame, uv):
    node = _node(tree, "ShaderNodeTexImage", name, x, y, frame)
    node.image = source.image
    node.interpolation = source.interpolation
    node.extension = source.extension
    if getattr(source, "image", None) is not None:
        node.image.colorspace_settings.name = source.image.colorspace_settings.name
    tree.links.new(uv.outputs["UV"], node.inputs["Vector"])
    return node


def build_gate_material(bangs, groups, owner):
    """`<bangs material>_SeeThroughGate`: draws nothing to the camera, casts a shadow as strong as the bangs are opaque."""
    source = first_material(bangs)
    if source is None or source.node_tree is None:
        return None
    main, type_mask, use_alpha, is_hair = bangs_gate_values(source)
    if main is None or getattr(main, "image", None) is None:
        return None
    layer = next((l.name for l in bangs.data.uv_layers if l.active_render), None)
    material = source.copy()
    material.name = fit(source.name, "_SeeThroughGate")
    drop_own_properties(material)
    material[OWNER] = owner
    material.surface_render_method = "DITHERED"
    material.use_transparent_shadow = True
    material.diffuse_color = (0.8, 0.8, 0.8, 0.0)
    tree = material.node_tree
    for node in list(tree.nodes):
        tree.nodes.remove(node)
    frame = _frame(tree, "Frame Gate Caster", "Shadow of the bangs where they let nothing through")
    uv = _node(tree, "ShaderNodeUVMap", "Bangs UV", 0, 0, frame, uv_map=layer or "")
    main_copy = _image_copy(tree, main, "Bangs Main Texture", 250, 100, frame, uv)
    gate = _node(tree, "ShaderNodeGroup", "Bangs Gate", 600, 0, frame)
    gate.node_tree = groups["NG_SeeThroughBangsGate"]
    tree.links.new(main_copy.outputs["Alpha"], gate.inputs["Main Alpha"])
    if type_mask is not None and getattr(type_mask, "image", None) is not None:
        mask_copy = _image_copy(tree, type_mask, "Bangs Type Mask", 250, -250, frame, uv)
        tree.links.new(mask_copy.outputs["Color"], gate.inputs["Type Mask"])
    gate.inputs["Use Type Mask"].default_value = use_alpha
    gate.inputs["Is Hair"].default_value = is_hair
    strength = _node(tree, "ShaderNodeMath", "Shadow Strength", 900, 0, frame, operation="SUBTRACT", use_clamp=False)
    strength.inputs[0].default_value = 1.0
    tree.links.new(gate.outputs["Gate"], strength.inputs[1])
    clear = _node(tree, "ShaderNodeBsdfTransparent", "Shadow Clear", 900, -200, frame)
    body = _node(tree, "ShaderNodeEmission", "Shadow Body", 900, -350, frame)
    mix = _node(tree, "ShaderNodeMixShader", "Shadow Mix", 1150, 0, frame)
    tree.links.new(strength.outputs[0], mix.inputs["Fac"])
    tree.links.new(clear.outputs["BSDF"], mix.inputs[1])
    tree.links.new(body.outputs["Emission"], mix.inputs[2])
    only = _node(tree, "ShaderNodeGroup", "Shadow Only", 1400, 0, frame)
    only.node_tree = groups["NG_SeeThroughShadowOnly"]
    out = _node(tree, "ShaderNodeOutputMaterial", "Material Output", 1650, 0, frame)
    tree.links.new(mix.outputs["Shader"], only.inputs["Shader"])
    tree.links.new(only.outputs["Shader"], out.inputs["Surface"])
    return material


def build_shadow_material(bangs, groups, owner):
    """`<bangs material>_SeeThroughShadow`: the bangs' surface, seen by shadow rays only."""
    source = first_material(bangs)
    if source is None or source.node_tree is None:
        return None
    material = source.copy()
    material.name = fit(source.name, "_SeeThroughShadow")
    drop_own_properties(material)
    material[OWNER] = owner
    material.diffuse_color = (material.diffuse_color[0], material.diffuse_color[1], material.diffuse_color[2], 0.0)
    tree = material.node_tree
    out = active_output(tree)
    if out is None or not out.inputs["Surface"].links:
        bpy.data.materials.remove(material)
        return None
    surface = out.inputs["Surface"].links[0].from_socket
    only = _node(tree, "ShaderNodeGroup", "Shadow Only", out.location.x - 250, out.location.y - 400)
    only.node_tree = groups["NG_SeeThroughShadowOnly"]
    tree.links.new(surface, only.inputs["Shader"])
    tree.links.new(only.outputs["Shader"], out.inputs["Surface"])
    return material


def replace_material(old, new):
    """Everything that used `old` uses `new`; `old` goes; `new` takes the plain name."""
    wanted = None
    if old is not None:
        wanted = old.name
        old.user_remap(new)
        bpy.data.materials.remove(old)
    if wanted is not None and new.name != wanted:
        new.name = wanted
    return new


# ---------------------------------------------------------------------- collections and objects

def collection_named(name):
    found = bpy.data.collections.get(name)
    return found if found is not None else bpy.data.collections.new(name)


def link_child(parent, child):
    if child.name not in parent.children and child is not parent:
        parent.children.link(child)


def exclude_elsewhere(scene, collection):
    """Excluded in every view layer but the front one."""
    from ..importer import finish
    for layer in scene.view_layers:
        if layer.name == FRONT_LAYER:
            continue
        entry = finish.layer_for(layer.layer_collection, collection)
        if entry is not None and not entry.exclude:
            entry.exclude = True


def parts_collection(scene):
    parts = collection_named(PARTS)
    if parts not in scene.collection.children_recursive:
        scene.collection.children.link(parts)
    return parts


def lamps_collection(scene):
    lamps = collection_named(LAMPS)
    link_child(parts_collection(scene), lamps)
    exclude_elsewhere(scene, lamps)
    return lamps


def character_collections(scene, character):
    from ..importer import finish
    home = finish.character_collection(scene, character)
    copies = collection_named(fit(character, "_SeeThrough"))
    link_child(home, copies)
    copies.color_tag = home.color_tag
    casters = collection_named(fit(character, "_SeeThroughCasters"))
    link_child(parts_collection(scene), casters)
    for collection in (copies, casters):
        exclude_elsewhere(scene, collection)
    return home, copies, casters


def new_helper(name, role, source, character, collection, flags):
    obj = bpy.data.objects.get(name)
    if obj is None or role_of(obj) != role:
        obj = bpy.data.objects.new(name, bpy.data.meshes.new(name))
    if obj.name not in collection.objects:
        for existing in list(obj.users_collection):
            existing.objects.unlink(obj)
        collection.objects.link(obj)
    obj.parent = None
    obj.matrix_world = Matrix.Identity(4)
    obj.lock_location = obj.lock_rotation = obj.lock_scale = (True, True, True)
    obj.hide_select = True
    obj["ww_character"] = character
    obj[ROLE] = role
    obj[SOURCE] = source
    obj[SOLID_HIDE] = 1
    obj.show_transparent = True
    for key, value in flags.items():
        if hasattr(obj, key):
            setattr(obj, key, value)
    return obj


COPY_FLAGS = dict(visible_camera=True, visible_shadow=False, visible_raycast=False, visible_diffuse=False,
                  visible_glossy=False, visible_transmission=False, visible_volume_scatter=False)
CASTER_FLAGS = dict(visible_camera=False, visible_shadow=True)
FS_FLAGS = dict(visible_camera=False, visible_shadow=True, visible_raycast=False, visible_diffuse=False,
                visible_glossy=False, visible_transmission=False, visible_volume_scatter=False)


def set_modifier(obj, name, group, values, report):
    md = obj.modifiers.get(name)
    if md is not None and md.node_group is not group:
        modifiers.remove(obj, md)
        md = None
    if md is None:
        md = obj.modifiers.new(name, "NODES")
        md.node_group = group
        md.show_viewport = md.show_render = True
    for lacking in write_inputs(md, values):
        warn(report, "%s has no input %s" % (group.name, lacking))
    return md


def join_blocks(armature, source, copy):
    """A copy built for a part that already has state blocks takes part in them."""
    if armature is None:
        return
    from ..animation import state_blocks
    for block_id in list(state_blocks.registry(armature)):
        state_blocks.add_target(armature, block_id, copy, source)


def copy_object_properties(source, copy):
    """The copy's materials read the colours and keyed values per object, so the copy carries the part's."""
    for key in list(source.keys()):
        if key.startswith(("ww_color_", "ww_blk_")) or key == "ww_colors_world":
            value = source[key]
            copy[key] = value.to_list() if hasattr(value, "to_list") else value


# ---------------------------------------------------------------------- build and rebuild

def front_check(scene, report):
    if scene.camera is None:
        warn(report, "no scene camera, nothing built")
        return False
    if not getattr(scene.eevee, "use_shadows", True):
        warn(report, "EEVEE shadows are off, nothing built")
        return False
    return True


def _body_gate_image(ctx, part_material, row):
    """The gate image of the through part: its gate node's image, else its overlay's map. Non-Color."""
    from . import textures
    tree = part_material.node_tree if part_material is not None else None
    node = tree.nodes.get(row.get("gate_node", "AOMap")) if tree is not None else None
    if node is not None and getattr(node, "image", None) is not None:
        return node.image
    if ctx is None:
        return None
    overlay = next((j for _n, base, j in getattr(ctx, "monster_overlays", None) or ()
                    if part_material is not None and base == source_name(part_material)), None)
    path = overlay.resolved.get("AOmap") if overlay is not None else None
    image = textures.load_image(path, ctx.report) if path is not None else None
    if image is not None:
        textures.set_colorspace(image, textures.NON_COLOR)
        textures.set_alpha_mode(image, textures.ALPHA_MODE)
    return image


def kelpie_route(plan, row):
    """One copy of the `seen` part with a constant push and a body gate; no lamps, no casters."""
    report, character, groups = plan["report"], plan["character"], plan["groups"]
    objects = plan["objects"]
    seen = next((o for o in objects if part_of_object(o) == row["seen"]), None)
    through = next((o for o in objects if part_of_object(o) == row["through"]), None)
    if seen is None or through is None:
        warn(report, "%s: no %s part for the route" % (character, row["seen"] if seen is None else row["through"]))
        return None
    ctx = plan.get("ctx")
    image = _body_gate_image(ctx, first_material(through), row)
    previous = None
    old = bpy.data.objects.get(seen.name + "_SeeThrough")
    if image is None and old is not None:
        md = old.modifiers.get(BODY_MODIFIER)
        ident = _ids(md.node_group).get("Gate Image") if md is not None and md.node_group else None
        previous = modifiers.get_input(md, ident) if ident else None
        image = previous if isinstance(previous, bpy.types.Image) else None
    if image is None:
        warn(report, "%s: no gate image, nothing built" % through.name, "texture")
        return None
    home, copies, _casters = character_collections(plan["scene"], character)
    material = build_copy_material(first_material(seen), groups, character, body_gate=True)
    if material is None:
        warn(report, "%s has no surface to copy" % first_material(seen).name)
        return None
    obj = new_helper(seen.name + "_SeeThrough", BODY_COPY, seen, character, copies, COPY_FLAGS)
    old_material = _material_input(obj)
    set_modifier(obj, COPY_MODIFIER, groups[COPY_GROUP],
                 {"Source": seen, "Material": material, "Push": float(row["push"]), "Trim To Stamp": False,
                  "Near Clip Limit": True}, report)
    set_modifier(obj, BODY_MODIFIER, groups[BODY_GROUP],
                 {"Body": through, "Gate Image": image, "UV Name": row.get("gate_uv", "UV0")}, report)
    if old_material is not None:
        replace_material(old_material, material)
    copy_object_properties(seen, obj)
    join_blocks(plan["armature"], seen, obj)
    through.visible_raycast = False
    home[PUSH_PROPERTY] = float(row["push"])
    say(report, "%s seen through %s, push %s m, body gate from %s" % (seen.name, through.name, row["push"], image.name))
    return [obj]


def face_route(plan):
    report, character, groups, scene = plan["report"], plan["character"], plan["groups"], plan["scene"]
    sources, bangs = plan["sources"], plan["bangs"]
    home, copies, casters = character_collections(scene, character)
    d = plan.get("push")
    if d is None:
        d = home.get(PUSH_PROPERTY)
    if d is None or plan["fresh"]:
        hair = plan.get("hair")
        skip = set(sources) | {bangs}
        others = [o for o in plan["objects"] if o not in skip and o.type == "MESH" and not o.hide_viewport
                  and not o.name.endswith("_FS")]
        result = bake_push(plan["armature"], sources, bangs, hair, others)
        if result is None:
            say(report, "no part of %s lies behind the bangs, nothing built" % ", ".join(o.name for o in sources))
            return None
        d, view, per_view = result
        home[PUSH_PROPERTY] = float(d)
        plan["view"] = view
        say(report, "push per view: %s" % ", ".join("%s %.4f" % (k, v) for k, v in per_view.items()))
    d = float(d)
    stats = []
    for obj in sources:
        mask = mask_image(first_material(obj))
        if plan["fresh"] or KEEP_ATTRIBUTE not in obj.data.attributes \
                or obj.data.get(KEEP_IMAGE) != (mask.name if mask is not None else ""):
            # A look that puts another mask on the part is trimmed to the new mask.
            kept, faces = bake_keep(obj, first_material(obj))
            stats.append("%d / %d" % (kept, faces))
    solid = solid_caster_material(groups)
    bangs_material = first_material(bangs)
    gate_material = build_gate_material(bangs, groups, character)
    if gate_material is None:
        warn(report, "%s has no main texture to read the gate from, nothing built" % bangs.name)
        return None
    made = []
    for obj in sources:
        material = build_copy_material(first_material(obj), groups, character)
        if material is None:
            warn(report, "%s has no surface to copy" % first_material(obj).name)
            continue
        helper = new_helper(obj.name + "_SeeThrough", COPY, obj, character, copies, COPY_FLAGS)
        old = _material_input(helper)
        set_modifier(helper, COPY_MODIFIER, groups[COPY_GROUP],
                     {"Source": obj, "Material": material, "Push": d, "Trim To Stamp": True, "Near Clip Limit": True,
                      "Bangs": bangs}, report)
        if old is not None:
            replace_material(old, material)
        copy_object_properties(obj, helper)
        join_blocks(plan["armature"], obj, helper)
        made.append(helper)
        if source_kind(obj) == "Face":
            lid = new_helper(obj.name + "_SeeThroughLid", LID, obj, character, casters, CASTER_FLAGS)
            set_modifier(lid, COPY_MODIFIER, groups[COPY_GROUP],
                         {"Source": obj, "Material": solid, "Push": d - 0.0005, "Trim To Stamp": False,
                          "Near Clip Limit": False}, report)
    gate = new_helper(bangs.name + "_SeeThroughGate", GATE, bangs, character, casters, CASTER_FLAGS)
    old = _material_input(gate)
    set_modifier(gate, COPY_MODIFIER, groups[COPY_GROUP],
                 {"Source": bangs, "Material": gate_material, "Push": d + 0.001, "Trim To Stamp": False,
                  "Near Clip Limit": False}, report)
    if old is not None:
        replace_material(old, gate_material)
    solid_bangs = new_helper(bangs.name + "_SeeThroughBangs", BANGS, bangs, character, casters, CASTER_FLAGS)
    set_modifier(solid_bangs, COPY_MODIFIER, groups[COPY_GROUP],
                 {"Source": bangs, "Material": solid, "Push": d + 0.001, "Trim To Stamp": False,
                  "Near Clip Limit": False}, report)
    shadow_source = bpy.data.objects.get(bangs.name + "_FS")
    if shadow_source is not None:
        shadow_material = build_shadow_material(bangs, groups, character)
        helper = new_helper(bangs.name + "_FS_SeeThrough", FS_COPY, shadow_source, character, casters, FS_FLAGS)
        old = _material_input_of(helper, PUSH_MODIFIER)
        set_modifier(helper, PUSH_MODIFIER, groups[PUSH_GROUP],
                     {"Source": shadow_source, "Push": d + 0.001, "Old Material": bangs_material,
                      "New Material": shadow_material, "Other Material": solid}, report)
        if old is not None and shadow_material is not None:
            replace_material(old, shadow_material)
        say(report, "face-shadow caster copy %s" % helper.name)
    else:
        say(report, "no face-shadow caster, no shadow copy")
    # Not enough on its own: with a refracting material in the scene the copy's blocker ray hits the bangs all the same.
    # The copies therefore also know the bangs (`Bangs` above) and leave out a hit at their distance.
    bangs.visible_raycast = False
    plan["stats"] = stats
    plan["d"] = d
    return made


def _material_input_of(obj, modifier_name, name="New Material"):
    md = obj.modifiers.get(modifier_name)
    if md is None or md.node_group is None:
        return None
    ident = _ids(md.node_group).get(name)
    value = modifiers.get_input(md, ident) if ident else None
    return value if isinstance(value, bpy.types.Material) else None


def build(plan):
    """Make (or, with `plan["fresh"]` false, update) the helpers of one character. Returns the copies made."""
    report, scene = plan["report"], plan["scene"]
    if not front_check(scene, report):
        return []
    groups = groups_from_compendium(plan.get("shader_blend"), plan.get("compendium_blend"), report)
    if groups is None:
        return []
    plan["groups"] = groups
    row = plan.get("row")
    if plan["fresh"]:
        remove_for(plan["character"], armature=plan.get("armature"))
    made = kelpie_route(plan, row) if row else (face_route(plan) if plan.get("sources") and plan.get("bangs") else None)
    scene_state(scene, report)
    bpy.context.view_layer.update()          # the first read of the evaluated copies is current
    if made is None:
        return []
    if not row:
        names = ", ".join(o.name.replace("_SeeThrough", "") for o in made)
        trim = ""
        if plan.get("stats"):
            trim = ", trimmed to %s faces" % " and ".join(plan["stats"])
        view = (" (from %s)" % plan["view"]) if plan.get("view") else ""
        say(report, "%s copied, push %.3f m%s%s" % (names, plan.get("d", 0.0), view, trim))
        say(report, "%s hidden from shader rays (the copy's blocker test)%s" % (
            plan["bangs"].name, "; the hair is one mesh, so all of it" if plan.get("one_mesh") else ""))
    return made


def run(ctx):
    """Stage 7, the last call: the copies of this character's face and eyes, and the scene parts they need."""
    if getattr(ctx, "see_through", True) is False:
        return []
    report = ctx.report
    if getattr(ctx, "related", False):
        say(report, "%s is a placed model, not built (use Rebuild See-Through)" % ctx.character)
        return []
    armature, scene = ctx.armature, ctx.scene
    if armature is None or scene is None:
        return []
    objects = [o for o in character_meshes(armature)] or [o for o in getattr(ctx, "parts", {}).values() if o.type == "MESH"]
    plan = dict(report=report, scene=scene, armature=armature, character=ctx.character, objects=objects, fresh=True, ctx=ctx,
                shader_blend=getattr(ctx, "shader_blend", None), compendium_blend=getattr(ctx, "compendium_blend", None))
    row = row_for(getattr(ctx, "model_path", None))
    if row is not None:
        plan["row"] = row
        return build(plan)
    bangs = getattr(ctx, "bangs", None)
    sources, skipped = pick_sources(objects, bangs, ctx, report)
    home = None
    if skipped:
        from ..importer import finish
        home = finish.character_collection(scene, ctx.character)
        home[SKIP_PROPERTY] = ",".join(skipped)
    if not sources:
        say(report, "no part with a see-through mask, nothing built")
        return []
    if bangs is None:
        say(report, "no bangs object, nothing built")
        return []
    hair = next((o for o in objects if source_kind(o) == "Hair" and o is not bangs), None) or bangs
    plan.update(sources=sources, bangs=bangs, hair=hair,
                one_mesh=routing.bangs_part_kind(ctx.model_path) == routing.HAIR_PART)
    return build(plan)


def rebuild(armature, report=None):
    """Make the helper materials and modifier inputs again from what the scene holds now. Objects, animation and the
    stored push distance are kept. Returns the copies."""
    if armature is None or armature.type != "ARMATURE":
        return []
    character = character_of(armature)
    scene = scene_of(armature)
    objects = character_meshes(armature)
    plan = dict(report=report, scene=scene, armature=armature, character=character, objects=objects, fresh=False, ctx=None)
    from ..core import prefs
    plan["shader_blend"] = prefs.shader_blend()
    plan["compendium_blend"] = prefs.compendium_blend()
    existing = helpers(character, COPIES)
    row = None
    if any(role_of(o) == BODY_COPY for o in existing):
        row = next((r for r in rows().values()
                    if any(part_of_object(o) == r["seen"] for o in objects)), None)
    if row is not None:
        plan["row"] = row
        return build(plan)
    bangs = find_bangs(armature)
    pointed = [o[SOURCE] for o in existing if isinstance(o.get(SOURCE), bpy.types.Object) and role_of(o) == COPY]
    sources = [o for o in pointed if o in objects]
    if not sources:
        sources, _skipped = pick_sources(objects, bangs, None, report)
    if not sources or bangs is None:
        say(report, "no part with a see-through mask or no bangs on %s, nothing built" % character)
        return []
    hair = next((o for o in objects if source_kind(o) == "Hair" and o is not bangs), None) or bangs
    plan.update(sources=sources, bangs=bangs, hair=hair)
    return build(plan)


def refresh(armature, report=None):
    """After an operator changed the part's materials: the copies are made again when the character has any."""
    return rebuild(armature, report) if copies_of(armature) else []


def owned_by(obj, armature):
    """True when the helper `obj` copies a part of `armature` (or that part's face-shadow caster), or its part is
    gone. Character names are unique only per scene: the same character in another scene keeps its own helpers."""
    source = obj.get(SOURCE)
    if not isinstance(source, bpy.types.Object):
        return True
    names = {o.name for o in armature.children_recursive}
    return source.name in names or (source.name.endswith("_FS") and source.name[:-3] in names)


def _materials_of(obj):
    """The materials a helper draws or reads: its slots and its modifiers' material inputs."""
    found = {slot.material for slot in obj.material_slots if slot.material is not None}
    for md in obj.modifiers:
        if md.type == "NODES" and md.node_group is not None:
            for ident in modifiers.input_identifiers(md.node_group).values():
                value = modifiers.get_input(md, ident)
                if isinstance(value, bpy.types.Material):
                    found.add(value)
    return found


def remove_for(character, report=None, armature=None):
    """Take away the character's helpers, helper materials and helper collections; give the bangs back their ray
    visibility. With `armature`, only the helpers of that armature's parts go, and the helper materials the same
    character in another scene still uses stay."""
    removed = []
    mine = helpers(character)
    if armature is not None:
        mine = [o for o in mine if owned_by(o, armature)]
    for obj in mine:
        for md in list(obj.modifiers):
            modifiers.remove(obj, md)
        mesh = obj.data
        removed.append(obj.name)
        bpy.data.objects.remove(obj)
        if mesh is not None and mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    kept = set()
    if armature is not None:
        for obj in helpers(character):
            kept |= _materials_of(obj)
    for material in [m for m in bpy.data.materials if m.get(OWNER) == character and m not in kept]:
        for part in [m for m in bpy.data.materials if m.get(COPY_OF) is material]:
            del part[COPY_OF]
        bpy.data.materials.remove(material)
    for name in (fit(character, "_SeeThrough"), fit(character, "_SeeThroughCasters")):
        collection = bpy.data.collections.get(name)
        if collection is not None and not collection.objects:
            bpy.data.collections.remove(collection)
    solid = bpy.data.materials.get(SOLID_CASTER)
    if solid is not None and solid.users == 0:
        bpy.data.materials.remove(solid)
    homes = [c for c in bpy.data.collections if c.get("ww_character") and naming.same(c.name, character)]
    if armature is not None:
        family = set(armature.children_recursive) | {armature}
        homes = [c for c in homes if any(o in family for o in c.all_objects)]
    for home in homes:
        for key in (PUSH_PROPERTY, SKIP_PROPERTY):
            if key in home:
                del home[key]
    for owner in bpy.data.objects:
        if owner.type == "ARMATURE" and character_of(owner) == character and armature in (None, owner):
            bangs = find_bangs(owner)
            if bangs is not None:
                bangs.visible_raycast = True
            for row in rows().values():
                for obj in owner.children_recursive:
                    material = first_material(obj)
                    if material is not None and routing.part_of(source_name(material)) == row["through"]:
                        obj.visible_raycast = True
    if report is not None and removed:
        say(report, "removed %s" % ", ".join(removed))
    return removed


# ---------------------------------------------------------------------- the scene

def _scene_objects(scene):
    names = set(scene.objects.keys())
    return [o for o in bpy.data.objects if o.name in names]


def sync_sets(scene):
    """The link-only sets hold exactly the objects of their roles."""
    present = _scene_objects(scene)
    result = {}
    for name, roles in SETS.items():
        wanted = [o for o in present if role_of(o) in roles]
        found = bpy.data.collections.get(name)
        if found is None and not wanted:
            continue
        home = found if found is not None else bpy.data.collections.new(name)
        home.use_fake_user = True
        for obj in list(home.objects):
            if obj not in wanted:
                home.objects.unlink(obj)
        for obj in wanted:
            if obj.name not in home.objects:
                home.objects.link(obj)
        result[name] = len(wanted)
    return result


def lamp_objects(scene):
    return {o[LAMP]: o for o in _scene_objects(scene) if o.get(LAMP) and o.type == "LIGHT"}


def sync_lamps(scene, report=None):
    """Four lamps while a lamp-gated copy exists, none otherwise. Returns (made, removed, reused)."""
    from . import face_shadow
    present = _scene_objects(scene)
    wanted = any(role_of(o) == COPY for o in present)
    found = lamp_objects(scene)
    if not wanted:
        for obj in found.values():
            data = obj.data
            bpy.data.objects.remove(obj)
            if data is not None and data.users == 0:
                bpy.data.lights.remove(data)
        return 0, len(found), 0
    home = lamps_collection(scene)
    reference = bpy.data.objects.get(face_shadow.REF_LIGHT)
    energy = reference.data.energy if reference is not None and reference.type == "LIGHT" else face_shadow.LIGHT_VALUES["energy"]
    made = 0
    for role, name, colour, factor, shadow, blockers in LAMP_ROWS:
        obj = found.get(role)
        if obj is None:
            obj = bpy.data.objects.new(name, bpy.data.lights.new(name, "POINT"))
            made += 1
        if obj.name not in home.objects:
            for existing in list(obj.users_collection):
                existing.objects.unlink(obj)
            home.objects.link(obj)
        obj[LAMP] = role
        obj[face_shadow.IGNORE] = 1
        light = obj.data
        for key in LAMP_COPIED:
            value = getattr(reference.data, key, None) if reference is not None and reference.type == "LIGHT" else None
            if value is None:
                value = face_shadow.LIGHT_VALUES.get(key)
            if value is not None and hasattr(light, key):
                setattr(light, key, value)
        light.color = colour
        light.energy = energy * factor
        light.use_shadow = shadow
        receivers = bpy.data.collections.get(RECEIVERS)
        if receivers is not None:
            obj.light_linking.receiver_collection = receivers
        casters = bpy.data.collections.get(blockers)
        if casters is not None:
            obj.light_linking.blocker_collection = casters
        if not any(c.type == "COPY_TRANSFORMS" for c in obj.constraints):
            obj.constraints.new("COPY_TRANSFORMS")
    retarget(scene)
    return made, 0, 4 - made


def retarget(scene):
    """The four lamps onto the current scene camera. Returns the lamps moved."""
    done = []
    for obj in lamp_objects(scene).values():
        constraint = next((c for c in obj.constraints if c.type == "COPY_TRANSFORMS"), None)
        if constraint is not None and scene.camera is not None and constraint.target is not scene.camera:
            constraint.target = scene.camera
            done.append(obj.name)
    return done


def tag_face_shadow_casters():
    """The face-shadow casters of older files get the Solid-view tag too."""
    from . import face_shadow
    home = bpy.data.collections.get(face_shadow.COLLECTION)
    tagged = []
    for obj in home.objects if home is not None else ():
        if obj.type == "MESH" and obj.name.endswith("_FS") and not obj.get(SOLID_HIDE):
            obj[SOLID_HIDE] = 1
            tagged.append(obj.name)
    return tagged


def scene_state(scene, report=None):
    """The scene parts repaired from what the file holds: the opacity value, the link-only sets, the lamps, the caster
    tags, the user-light blocker set and the Solid-view state. Returns {copies, casters, lamps}."""
    if scene is None:
        return {}
    if scene.get(OPACITY) is None:
        scene[OPACITY] = OPACITY_DEFAULT
    tag_face_shadow_casters()
    sync_sets(scene)
    made, removed, reused = sync_lamps(scene, report)
    present = _scene_objects(scene)
    from . import env_lights
    env_lights.sync_blockers(scene)
    try:
        from . import solid_view
        solid_view.apply_now()              # with no 3D view open it changes nothing
    except Exception as error:              # noqa: BLE001 -- the Solid-view pass must not stop the build: say it
        if report is not None:
            warn(report, "the Solid-view pass failed (%s); helpers may still draw in Solid view" % error)
        else:
            print("see-through: the Solid-view pass failed: %s" % error)
    result = dict(copies=sum(1 for o in present if role_of(o) in COPIES),
                  casters=sum(1 for o in present if role_of(o) in CASTERS), lamps=len(lamp_objects(scene)))
    if report is not None and (made or removed):
        say(report, "lamps %s for camera %s" % ("added" if made else "removed", scene.camera.name if scene.camera else "none"))
    return result


def follow(obj):
    """After a state changes `obj`: its copies are hidden while the part is hidden, its mask is off, or a state
    material is on it; its lid casters while the face is hidden."""
    if obj is None:
        return
    for helper in helpers(None):
        if helper.get(SOURCE) is not obj:
            continue
        role = role_of(helper)
        hidden = obj.hide_viewport or obj.hide_render
        if role in COPIES and not hidden:
            material = first_material(obj)
            used = _material_input(helper)
            hidden = material is None or (used is not None and material.get(COPY_OF) is not used)
            if not hidden and role == COPY:
                node = material.node_tree.nodes.get(routing.HET_NODE) if material.node_tree is not None else None
                hidden = node is None or getattr(node, "image", None) is None
        if role in COPIES or role == LID:
            if helper.hide_viewport != hidden or helper.hide_render != hidden:
                helper.hide_viewport = helper.hide_render = hidden


# ---------------------------------------------------------------------- existing scenes

OLD_ENTRY, OLD_GROUPS, OLD_LAYER, OLD_AOVS = "WW_SeeThrough", ("WW_SeeThrough", "CMP_SeeThrough"), "NoBangs", ("SeeThrough", "SeeThroughGate")


def _reads_layer(layer):
    for tree in [g for g in bpy.data.node_groups if g.bl_idname == "CompositorNodeTree"] + [
            s.compositing_node_group for s in bpy.data.scenes if getattr(s, "compositing_node_group", None) is not None]:
        if tree.name in OLD_GROUPS:
            continue
        if any(n.bl_idname == "CompositorNodeRLayers" and n.layer == layer for n in tree.nodes):
            return tree.name
    return None


def drop_old_route(scene, report=None):
    """Update Scene Dependencies: the earlier see-through route's compositor entry, groups, view layer and AOVs go.
    Returns the list of what was removed."""
    removed = []
    entries = getattr(scene, "compositor_effects", None)
    if entries is not None:
        for entry in [e for e in entries if e.name == OLD_ENTRY or (e.node_group is not None and e.node_group.name == OLD_ENTRY)]:
            entries.remove(entry)
            removed.append("compositor entry %s" % OLD_ENTRY)
    for name in OLD_GROUPS:
        group = bpy.data.node_groups.get(name)
        if group is None:
            continue
        users = bpy.data.user_map(subset=[group]).get(group, set())
        if all(u in (group,) or (isinstance(u, bpy.types.NodeTree) and u.name in OLD_GROUPS) for u in users):
            group.use_fake_user = False
            bpy.data.node_groups.remove(group)
            removed.append("group %s" % name)
    layer = scene.view_layers.get(OLD_LAYER)
    if layer is not None:
        reader = _reads_layer(OLD_LAYER)
        if reader is not None:
            warn(report, "the %s view layer is kept: %s still reads it" % (OLD_LAYER, reader))
        elif len(scene.view_layers) > 1:
            scene.view_layers.remove(layer)
            removed.append("view layer %s" % OLD_LAYER)
    for view_layer in scene.view_layers:
        gone = False
        for aov in [a for a in view_layer.aovs if a.name in OLD_AOVS]:
            view_layer.aovs.remove(aov)
            removed.append("AOV %s of %s" % (aov.name, view_layer.name))
            gone = True
        if gone:
            view_layer.update_render_passes()
    bangs = next((c for c in bpy.data.collections if naming.strip_suffix(c.name) == "Bangs"), None)
    for child in bangs.children if bangs is not None else ():
        if child.name.endswith("_Main"):
            warn(report, "%s sits inside the shared Bangs collection (an older route): import the model again for the new "
                         "route" % child.name)
    if report is not None and removed:
        say(report, "old see-through parts removed: %s" % ", ".join(removed))
    return removed


def old_route_present(scene):
    """True when the scene still holds a part of the earlier route (Run Setup warns, Update removes)."""
    return (scene.view_layers.get(OLD_LAYER) is not None or any(a.name in OLD_AOVS for v in scene.view_layers for a in v.aovs)
            or any(e.name == OLD_ENTRY for e in getattr(scene, "compositor_effects", ())))


def missing_on(scene):
    """The characters with a see-through mask on a part and no copy."""
    found = []
    for armature in _scene_objects(scene):
        if armature.type != "ARMATURE" or not armature.get(multi.CHARACTER_PROPERTY):
            continue
        parts = [o for o in character_meshes(armature) if mask_image(first_material(o)) is not None]
        if parts and not copies_of(armature):
            found.append(character_of(armature))
    return found


# ---------------------------------------------------------------------- registration

def register():
    bpy.types.Scene.ww_see_through_opacity = bpy.props.FloatProperty(
        name="See-Through Opacity", min=0.0, max=1.0, default=OPACITY_DEFAULT, subtype="FACTOR",
        description="How strongly the eyes and brows show through the hair in front of them. Blender-side control.")


def unregister():
    if hasattr(bpy.types.Scene, "ww_see_through_opacity"):
        del bpy.types.Scene.ww_see_through_opacity
