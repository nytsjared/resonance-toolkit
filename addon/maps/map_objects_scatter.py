"""Scatter copies of an imported foliage object: more points on the object that already instances the mesh.

A foliage object imported from the mesh catalog is one point object (`map_instancing`): each copy is one point, and
the instancer draws the one shared mesh at every point. So a thousand copies cost a thousand vertices and nothing
else, and the shadow proxy, which shares the point data, follows by itself. This module adds points inside a circle
round the 3D cursor or over the surface of the selected meshes, one at the cursor, or takes them away again.
"""

import math
import random

from mathutils import Quaternion, Vector

OBJECT_TAG = "ww_object"                # on an imported object: the game package of its mesh (the first, on a point object)
POINT_TAG = "ww_object_points"          # on a foliage point object: its scatter settings
MAX_POINTS = 20000
ROTATION, SCALE, INDEX = "rotation", "scale", "mesh_index"
SIZE_ATTRIBUTE = "lod_radius"
FIELDS = {"FLOAT": "value", "INT": "value", "BOOLEAN": "value", "QUATERNION": "value", "INT32_2D": "value",
          "FLOAT_VECTOR": "vector", "FLOAT2": "vector", "FLOAT_COLOR": "color", "BYTE_COLOR": "color"}


def is_scatterable(obj):
    """A foliage point object this module can add points to."""
    return obj is not None and obj.type == "MESH" and obj.get(OBJECT_TAG) is not None and bool(
        obj.get(POINT_TAG)) and len(obj.data.vertices) > 0


def templates(obj):
    """{mesh index: first point of the object that uses it}: the copies take their other values from these."""
    found = {}
    data = obj.data.attributes.get(INDEX)
    if data is None:
        return found
    for point, item in enumerate(data.data):
        found.setdefault(item.value, point)
    return found


def _copy_point(mesh, source, target):
    for attribute in mesh.attributes:
        if attribute.domain != "POINT" or attribute.name == "position":
            continue
        field = FIELDS.get(attribute.data_type)
        if field is not None:
            setattr(attribute.data[target], field, getattr(attribute.data[source], field))


def add_points(obj, places):
    """Add a point for each (location, rotation, scale factor, mesh index) of `places` (world place, Quaternion, a
    number, the index of a mesh the object already instances). Returns the number added."""
    mesh = obj.data
    known = templates(obj)
    places = [p for p in places if p[3] in known][:max(0, MAX_POINTS - len(mesh.vertices))]
    if not places:
        return 0
    first = len(mesh.vertices)
    inverse = obj.matrix_world.inverted()
    turn = inverse.to_quaternion()
    mesh.vertices.add(len(places))
    for number, (location, rotation, factor, index) in enumerate(places):
        at = first + number
        _copy_point(mesh, known[index], at)
        mesh.vertices[at].co = inverse @ location
        mesh.attributes[ROTATION].data[at].value = turn @ rotation
        base = mesh.attributes[SCALE].data[known[index]].vector
        mesh.attributes[SCALE].data[at].vector = (base[0] * factor, base[1] * factor, base[2] * factor)
        size = mesh.attributes.get(SIZE_ATTRIBUTE)
        if size is not None:
            size.data[at].value = size.data[known[index]].value * factor
    mesh.update()
    obj.update_tag()
    return len(places)


def reset_to_one(obj, location=None):
    """Keep one point (the first), put it at `location` when given; every other point goes. Returns the number removed."""
    mesh = obj.data
    count = len(mesh.vertices)
    if count <= 1:
        if location is not None and count == 1:
            mesh.vertices[0].co = obj.matrix_world.inverted() @ Vector(location)
            mesh.update()
        return 0
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.verts.ensure_lookup_table()
    bmesh.ops.delete(bm, geom=list(bm.verts)[1:], context="VERTS")
    bm.to_mesh(mesh)
    bm.free()
    if location is not None:
        mesh.vertices[0].co = obj.matrix_world.inverted() @ Vector(location)
    mesh.update()
    obj.update_tag()
    return count - 1


# ------------------------------------------------------------------- where the copies go

def _ground(scene, depsgraph, x, y, top, skip):
    """(place, normal) of the ground below (x, y), starting at height `top`; the plain level when nothing is there."""
    origin = Vector((x, y, top))
    for _try in range(4):
        hit, place, normal, _face, found, _matrix = scene.ray_cast(depsgraph, origin, Vector((0, 0, -1)))
        if not hit:
            break
        if found is not None and (found.get(OBJECT_TAG) is not None or found in skip):
            origin = place - Vector((0, 0, 0.001))
            continue
        return place, normal
    return None, Vector((0, 0, 1))


def circle_places(scene, depsgraph, centre, radius, count, rng, skip=()):
    """`count` (place, normal) spread evenly over the circle round `centre`, dropped onto what lies below."""
    found = []
    if radius <= 0.0:                       # one copy exactly at the cursor
        return [(centre.copy(), Vector((0, 0, 1)))] * count
    for _n in range(count):
        angle, distance = rng.uniform(0.0, math.tau), radius * math.sqrt(rng.random())
        x, y = centre.x + distance * math.cos(angle), centre.y + distance * math.sin(angle)
        place, normal = _ground(scene, depsgraph, x, y, centre.z + 500.0, skip)
        if place is None:
            place = Vector((x, y, centre.z))
        found.append((place, normal))
    return found


def surface_places(objects, count, rng):
    """`count` (place, normal) spread by area over the surface of the mesh objects."""
    triangles, weights = [], []
    for obj in objects:
        mesh = obj.data
        mesh.calc_loop_triangles()
        world = obj.matrix_world
        normal_matrix = world.to_3x3().inverted_safe().transposed()
        for tri in mesh.loop_triangles:
            a, b, c = (world @ mesh.vertices[i].co for i in tri.vertices)
            area = (b - a).cross(c - a).length * 0.5
            if area > 0.0:
                triangles.append((a, b, c, (normal_matrix @ tri.normal).normalized()))
                weights.append(area)
    if not triangles:
        return []
    found = []
    for tri in rng.choices(triangles, weights=weights, k=count):
        u, v = rng.random(), rng.random()
        if u + v > 1.0:
            u, v = 1.0 - u, 1.0 - v
        a, b, c, normal = tri
        found.append((a + (b - a) * u + (c - a) * v, normal))
    return found


def rotation_for(normal, align, spin, rng):
    """The rotation of a copy: yaw at random when `spin`, standing along the ground's normal when `align`."""
    turn = Quaternion((0.0, 0.0, 1.0), rng.uniform(0.0, math.tau) if spin else 0.0)
    if align and normal is not None:
        return Vector((0.0, 0.0, 1.0)).rotation_difference(normal) @ turn
    return turn


def scatter(scene, depsgraph, obj, mode, centre, radius, count, seed, scale_range, spin, align, surfaces=()):
    """Add `count` copies to `obj` by `mode` ("CURSOR": a circle at `centre`; "SURFACE": over `surfaces`). The mesh of
    each copy is picked at random among the meshes the object instances. Returns the number added."""
    rng = random.Random(seed)
    count = max(0, min(int(count), MAX_POINTS))
    if mode == "SURFACE":
        found = surface_places(surfaces, count, rng)
    else:
        found = circle_places(scene, depsgraph, centre, radius, count, rng, skip=set(surfaces))
    indices = sorted(templates(obj))
    low, high = min(scale_range), max(scale_range)
    places = [(place, rotation_for(normal, align, spin, rng), rng.uniform(low, high), rng.choice(indices))
              for place, normal in found]
    return add_points(obj, places)
