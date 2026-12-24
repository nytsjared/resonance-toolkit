"""The body-mesh collider for Bake Physics: the character's skin, split by its vertex weights into pieces that move
with their bones.

**The pieces.** Every mesh the armature deforms is read at rest. Each face goes to the bone that carries the most of
its vertices' weight, and is kept in that bone's rest space. A face whose bone is a physics chain bone, or a bone
under one, is left out, so the chains never collide with their own hair or cloth. A piece moves rigidly with its
bone, so a step between two frames reads the bone's interpolated pose and nothing is rebuilt.

**The editable collider.** Show Collider makes the pieces one object the user can edit, `<Char>_PhysicsCollider`:
the faces at rest in the armature's space, each face's bone in the face attribute `ww_bone` (an index into the
object's `ww_collider_bones`), a colour per bone, drawn as wire, never rendered. The user can delete faces (a
sleeve), add or move faces, and give selected faces another bone. Bake Physics reads this object when it exists
(`pieces_from_object`), else the automatic split.

**The push.** A chain bone closer to the surface than its radius is pushed out along the face's normal to its radius,
but never deeper than its animated place already is: a bone the animation puts inside the body (a hair root under the
scalp) stays as deep as the animation has it. Both places are measured against the same piece: where two pieces
overlap (a collar over the neck), a chain that swung out from under one of them must be able to go back. A bone
further than `REACH_CM` under the surface is not found.
"""

import re

import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

REACH_CM = 20.0                 # how deep under the surface a bone is still found and pushed out
FACE_SHADOW_SUFFIX = "_FS"      # the face-shadow caster copies the bangs; it is not skin


def body_meshes(armature):
    """The meshes the armature deforms, without the face-shadow casters."""
    from ..core import naming
    found = []
    for obj in armature.children_recursive:
        if obj.type != "MESH" or naming.strip_suffix(obj.name).endswith(FACE_SHADOW_SUFFIX):
            continue
        if any(m.type == "ARMATURE" and m.object == armature for m in obj.modifiers):
            found.append(obj)
    return found


def family(name):
    """A bone's name family: its name up to the first digit (`Bone_Piao184_R` is `Bone_Piao`)."""
    match = re.match(r"\D+", name)
    return match.group(0) if match else name


def excluded_bones(armature, roots):
    """The bones that are cloth, not body: every bone of a name family the chain roots belong to (the game also
    animates ribbons of those families by clip, without physics), and every bone under one."""
    families = {family(name) for name in roots}
    found = set()
    for bone in armature.data.bones:
        if bone.name in found or family(bone.name) not in families:
            continue
        found.add(bone.name)
        found.update(child.name for child in bone.children_recursive)
    return found


class Piece:
    __slots__ = ("bone", "tree", "centre", "radius", "faces")

    def __init__(self, bone, tree, centre, radius, faces):
        self.bone, self.tree, self.centre, self.radius, self.faces = bone, tree, centre, radius, faces


def pieces(armature, excluded):
    """[Piece] of the body meshes: faces grouped by the bone carrying most of their weight, in its rest space (m)."""
    return build(armature, faces_by_bone(armature, excluded))


def faces_by_bone(armature, excluded):
    """{bone: (remap, points, faces)} of the body meshes, points at rest in the armature's space (m)."""
    bones = armature.data.bones
    to_armature = armature.matrix_world.inverted()
    per_bone = {}
    for obj in body_meshes(armature):
        mesh = obj.data
        deform = {g.index: g.name for g in obj.vertex_groups if g.name in bones and bones[g.name].use_deform}
        if not deform:
            continue
        count = len(mesh.vertices)
        flat = np.empty(count * 3, dtype=np.float64)
        mesh.vertices.foreach_get("co", flat)
        matrix = np.array(to_armature @ obj.matrix_world)
        cos = flat.reshape(count, 3) @ matrix[:3, :3].T + matrix[:3, 3]
        weights = [[(deform[g.group], g.weight) for g in v.groups if g.group in deform and g.weight > 0.0]
                   for v in mesh.vertices]
        for polygon in mesh.polygons:
            totals = {}
            indices = polygon.vertices
            for index in indices:
                for name, weight in weights[index]:
                    totals[name] = totals.get(name, 0.0) + weight
            if not totals:
                continue
            bone = max(totals, key=totals.get)
            if bone in excluded:
                continue
            entry = per_bone.setdefault(bone, ({}, [], []))
            remap, points, faces = entry
            face = []
            for index in indices:
                key = (obj.name, index)
                if key not in remap:
                    remap[key] = len(points)
                    points.append(cos[index])
                face.append(remap[key])
            faces.append(face)
    return per_bone


def build(armature, per_bone):
    """[Piece] from {bone: (remap, points in the armature's rest space, faces)}."""
    bones = armature.data.bones
    found = []
    for bone, (_remap, points, faces) in per_bone.items():
        if bone not in bones or not faces:
            continue
        rest = np.array(bones[bone].matrix_local.inverted())
        local = np.array(points) @ rest[:3, :3].T + rest[:3, 3]
        centre = local.mean(axis=0)
        radius = float(np.sqrt(((local - centre) ** 2).sum(axis=1)).max())
        tree = BVHTree.FromPolygons([Vector(p) for p in local], faces)
        found.append(Piece(bone, tree, Vector(centre), radius, len(faces)))
    return found


class Placed:
    """The pieces at one step, in component space (cm)."""

    def __init__(self, items, centres, radii):
        self.items, self.centres, self.radii = items, centres, radii

    def near(self, centre, reach):
        """The pieces within `reach` cm of `centre`, as an index array."""
        if not self.items:
            return np.zeros(0, dtype=np.int64)
        gap = np.sqrt(((self.centres - np.array(centre)) ** 2).sum(axis=1)) - self.radii
        return np.nonzero(gap <= reach)[0]

    def nearest(self, location, candidates):
        """(signed distance cm, outward normal, piece) of the nearest surface within `REACH_CM`, or None."""
        if not len(candidates):
            return None
        candidates = np.asarray(candidates)
        gap = np.sqrt(((self.centres[candidates] - np.array(location)) ** 2).sum(axis=1)) - self.radii[candidates]
        # A piece is no nearer than its bounding sphere, so the pieces are tried nearest sphere first and the search
        # stops at the first sphere further than the best surface found.
        order = np.argsort(gap)
        best = None
        reach = REACH_CM / 100.0
        for k, bound in zip(candidates[order], gap[order]):
            if bound > REACH_CM or (best is not None and bound / 100.0 >= best[0]):
                break
            tree, to_local, rotation = self.items[k]
            local = to_local @ location
            co, normal, _index, distance = tree.find_nearest(local, reach if best is None else best[0])
            if co is not None and (best is None or distance < best[0]):
                best = (distance, local, co, normal, rotation, k)
        if best is None:
            return None
        _distance, local, co, normal, rotation, piece = best
        return (local - co).dot(normal) * 100.0, (rotation @ normal).normalized(), piece

    def depth(self, location, piece):
        """The signed distance in cm from one piece's surface, however far away."""
        tree, to_local, _rotation = self.items[piece]
        local = to_local @ location
        co, normal, _index, _distance = tree.find_nearest(local)
        return (local - co).dot(normal) * 100.0 if co is not None else 0.0

    def crossing(self, start, end, candidates, animated):
        """(place cm, outward normal) where a move from outside a surface to behind it passes through, or None.
        Going back to an `animated` place behind the same surface is not stopped.

        A thin open sheet (a coat panel) has no inside: a bone that passes through it in one step is behind it and
        the nearest-surface push alone would send it on through. A move from behind a surface out is not stopped."""
        move = end - start
        length = move.length
        if length <= 1e-6 or not len(candidates):
            return None
        candidates = np.asarray(candidates)
        middle = np.array(start + move * 0.5)
        gap = np.sqrt(((self.centres[candidates] - middle) ** 2).sum(axis=1)) - self.radii[candidates] - length * 0.5
        best = None
        for k in candidates[gap <= 0.0]:
            tree, to_local, rotation = self.items[k]
            origin = to_local @ start
            direction = to_local @ end - origin
            span = direction.length
            if span <= 0.0:
                continue
            co, normal, _index, distance = tree.ray_cast(origin, direction / span, span)
            if co is None or normal.dot(direction) >= 0.0:
                continue
            if (best is None or distance / span < best[0]) and not (
                    (to_local @ animated - co).dot(normal) < 0.0 and self.depth(animated, k) < 0.0):
                best = (distance / span, normal, rotation)
        if best is None:
            return None
        part, normal, rotation = best
        return start + move * part, (rotation @ normal).normalized()


class Collider:
    """The body-mesh pieces, placed once per simulation step and shared by every group."""

    def __init__(self, pieces):
        self.pieces = pieces
        self.placed = {}
        self.to_cm = Matrix.Scale(0.01, 4)

    def bones(self):
        return {piece.bone for piece in self.pieces}

    def at(self, step, pose, inverse_delta):
        """The pieces placed for one step: `pose` is {bone: (pose matrix, rest)}, `inverse_delta` takes `Root`'s move
        out."""
        found = self.placed.get(step)
        if found is not None:
            return found
        items, centres, radii = [], [], []
        for piece in self.pieces:
            sampled = pose.get(piece.bone)
            if sampled is None:
                continue
            matrix = inverse_delta @ sampled[0]
            items.append((piece.tree, matrix.inverted_safe() @ self.to_cm, matrix.to_3x3().normalized()))
            centres.append(tuple((matrix @ piece.centre) * 100.0))
            radii.append(piece.radius * 100.0)
        found = Placed(items, np.array(centres).reshape(-1, 3), np.array(radii))
        self.placed[step] = found
        return found

    def push(self, placed, candidates):
        """The collision for one chain at one step: (location, radius, animated location, location before the move or
        None) -> location. A move through a surface from outside is stopped on the outside first."""
        def collide(location, radius, animated, previous=None):
            if previous is not None:
                crossed = placed.crossing(previous, location, candidates, animated)
                if crossed is not None:
                    where, normal = crossed
                    return where + normal * radius
            hit = placed.nearest(location, candidates)
            if hit is None or hit[0] >= radius:
                return location
            depth, normal, piece = hit
            allowed = min(radius, placed.depth(animated, piece))
            if depth < allowed:
                location = location + normal * (allowed - depth)
            return location
        return collide


# ---------------------------------------------------------------------- the editable collider

COLLIDER_SUFFIX = "_PhysicsCollider"
OWNER = "ww_collider_of"            # on the collider object: the armature it is for
BONES = "ww_collider_bones"         # on the collider object: the bone names `ww_bone` indexes
BONE_ATTRIBUTE = "ww_bone"          # a face attribute: the bone the face moves with
COLOR_ATTRIBUTE = "ww_bone_color"   # a corner colour per bone, for Solid ▸ Attribute display


def collider_object(armature):
    """The armature's editable collider, or None."""
    import bpy
    if armature is None:
        return None
    return next((o for o in bpy.data.objects if o.type == "MESH" and o.get(OWNER) == armature), None)


def bone_color(name):
    """A stable colour per bone name."""
    import colorsys
    import zlib
    hue = (zlib.crc32(name.encode("utf-8")) % 360) / 360.0
    return colorsys.hsv_to_rgb(hue, 0.65, 0.95) + (1.0,)


def paint(obj):
    """The per-bone colours again, from the faces' bones."""
    mesh = obj.data
    names = list(obj.get(BONES) or [])
    owner = mesh.attributes.get(BONE_ATTRIBUTE)
    colors = mesh.attributes.get(COLOR_ATTRIBUTE) or mesh.attributes.new(COLOR_ATTRIBUTE, "BYTE_COLOR", "CORNER")
    if owner is None:
        return
    for polygon in mesh.polygons:
        index = owner.data[polygon.index].value
        color = bone_color(names[index]) if 0 <= index < len(names) else (0.5, 0.5, 0.5, 1.0)
        for loop in polygon.loop_indices:
            colors.data[loop].color = color
    mesh.color_attributes.active_color = colors


def make_object(armature, excluded, name):
    """The automatic split as an object of its own, `name`, parented to the armature at rest. Returns it."""
    import bpy
    per_bone = faces_by_bone(armature, excluded)
    names = sorted(per_bone)
    points, faces, owners = [], [], []
    for index, bone in enumerate(names):
        _remap, bone_points, bone_faces = per_bone[bone]
        base = len(points)
        points.extend(tuple(float(c) for c in p) for p in bone_points)
        for face in bone_faces:
            faces.append([base + i for i in face])
            owners.append(index)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(points, [], faces)
    mesh.update()
    attribute = mesh.attributes.new(BONE_ATTRIBUTE, "INT", "FACE")
    attribute.data.foreach_set("value", owners)
    obj = bpy.data.objects.new(name, mesh)
    obj[OWNER] = armature
    obj[BONES] = names
    for collection in armature.users_collection:
        collection.objects.link(obj)
    obj.parent = armature
    obj.matrix_parent_inverse = Matrix.Identity(4)
    obj.matrix_world = armature.matrix_world.copy()
    obj.display_type = "WIRE"
    obj.hide_render = True
    paint(obj)
    return obj


def pieces_from_object(armature, obj):
    """[Piece] of the editable collider: its faces grouped by their `ww_bone`, in each bone's rest space."""
    mesh = obj.data
    names = list(obj.get(BONES) or [])
    owner = mesh.attributes.get(BONE_ATTRIBUTE)
    if owner is None or not names:
        return []
    to_armature = armature.matrix_world.inverted() @ obj.matrix_world
    count = len(mesh.vertices)
    flat = np.empty(count * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", flat)
    matrix = np.array(to_armature)
    cos = flat.reshape(count, 3) @ matrix[:3, :3].T + matrix[:3, 3]
    per_bone = {}
    for polygon in mesh.polygons:
        index = owner.data[polygon.index].value
        if not 0 <= index < len(names):
            continue
        remap, points, faces = per_bone.setdefault(names[index], ({}, [], []))
        face = []
        for vertex in polygon.vertices:
            if vertex not in remap:
                remap[vertex] = len(points)
                points.append(cos[vertex])
            face.append(remap[vertex])
        faces.append(face)
    return build(armature, per_bone)


def assign(obj, bone, selected):
    """Faces `selected` (indices) of the collider move with `bone` from now on. Returns the count."""
    names = list(obj.get(BONES) or [])
    if bone not in names:
        names.append(bone)
        obj[BONES] = names
    owner = obj.data.attributes.get(BONE_ATTRIBUTE) or obj.data.attributes.new(BONE_ATTRIBUTE, "INT", "FACE")
    index = names.index(bone)
    for face in selected:
        owner.data[face].value = index
    paint(obj)
    return len(selected)
