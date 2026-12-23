"""The shapes the panel is drawn with.

Each shape says what kind of control it is: a **triangle** for a one-sided slider, a **diamond**
for a two-sided one, a **square** for a pad, and one rounded **outline** behind the whole panel.

Outlines, not surfaces, so the panel reads over the face instead of hiding it.

No track shapes: the widget *is* the handle and its bone's `Limit Location` bounds it. Drawing
the range as well doubles the lines on screen and makes the panel unreadable.
"""

import math

import bpy

PREFIX = "WGT_Face_"
TRIANGLE = PREFIX + "Triangle"
DIAMOND = PREFIX + "Diamond"
SQUARE = PREFIX + "Square"
PANEL = PREFIX + "Panel"

# The marks' size as a fraction of the travel `T`.
MARK = 0.55
SEGMENTS = 24


def outline(name, points):
    existing = bpy.data.meshes.get(name)
    if existing is not None:
        bpy.data.meshes.remove(existing)
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(x, y, 0.0) for x, y in points],
                     [(i, (i + 1) % len(points)) for i in range(len(points))], [])
    mesh.update()
    return mesh


def stadium(name, half_width, half_height, segments=SEGMENTS):
    """A rounded rectangle, the outline drawn behind the whole panel."""
    radius = min(half_height, half_width) * 0.45
    straight_x = half_width - radius
    straight_y = half_height - radius
    points = []
    for quadrant, (cx, cy) in enumerate(((straight_x, straight_y),
                                         (-straight_x, straight_y),
                                         (-straight_x, -straight_y),
                                         (straight_x, -straight_y))):
        base = 90.0 * quadrant
        for step in range(segments // 4 + 1):
            angle = math.radians(base + 90.0 * step / (segments // 4))
            points.append((cx + math.cos(angle) * radius,
                           cy + math.sin(angle) * radius))
    return outline(name, points)


def object_for(mesh, target):
    existing = bpy.data.objects.get(mesh.name)
    if existing is not None and existing.data is mesh:
        return existing
    if existing is not None:
        bpy.data.objects.remove(existing, do_unlink=True)
    made = bpy.data.objects.new(mesh.name, mesh)
    target.objects.link(made)
    made.hide_viewport = True
    made.hide_render = True
    return made


def own_name(shape, character):
    """`WGT_Face_<Char>_<Shape>`: each character keeps its own shapes, sized for its own head."""
    return PREFIX + character + "_" + shape[len(PREFIX):] if character else shape


def build(target, travel, height, character=""):
    """Every shape, sized from the head. Returns {kind: object}."""
    size = travel * MARK
    meshes = {
        "triangle": outline(own_name(TRIANGLE, character), [(0.0, size), (-size, -size), (size, -size)]),
        "diamond": outline(own_name(DIAMOND, character), [(0.0, size), (-size, 0.0),
                                                          (0.0, -size), (size, 0.0)]),
        "square": outline(own_name(SQUARE, character), [(-travel, travel), (travel, travel),
                                                        (travel, -travel), (-travel, -travel)]),
    }
    return {kind: object_for(mesh, target) for kind, mesh in meshes.items()}


def panel(target, half_width, half_height, character=""):
    return object_for(stadium(own_name(PANEL, character), half_width, half_height), target)


def apply(pose, shape):
    if shape is None:
        return False
    pose.custom_shape = shape
    pose.use_custom_shape_bone_size = False
    return True
