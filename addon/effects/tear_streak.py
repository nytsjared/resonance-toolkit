"""The two geometry-node groups the tears use, built here and reused while their build number matches.

* `GN_TearSkinHug` moves every point onto the skin: the nearest point of the character's Face (its skin material's
  faces only, so the outline shell is left out), lifted along the skin's normal by `Lift`. It reads the Face as it is
  evaluated now, so expressions and shape keys move the tear with the skin. Its `Skin Normal` output is the skin's
  normal under each point.
* `GN_TearStreak` turns the streak's curve into the tear: the curve is resampled, laid on the skin, smoothed, laid on
  the skin again at `Lift` (both times through `GN_TearSkinHug`), and swept with an oval section whose `Half Width`
  lies along the skin's normal. Over `End Taper` at each end the section narrows to a point along a quarter
  circle, so the streak is closed and rounded; the curve's own point radius scales the section too. UV0 runs
  around the section (u) and from the curve's first point to its last (v), which the material's `Reveal` grows along.
  `Hide` above one half leaves nothing. Because the result is always laid on the skin, moving a control point away
  from the face moves the streak less than the point.
"""

import bpy

HUG, STREAK = "GN_TearSkinHug", "GN_TearStreak"
BUILD = "ww_tear_build"
BUILD_NUMBER = 3


def _socket(sockets, name, kind=None):
    """The socket called `name`, preferring an enabled one of socket type `kind` where a node keeps several."""
    named = [s for s in sockets if s.name == name]
    for test in (lambda s: s.enabled and (kind is None or s.type == kind), lambda s: s.enabled, lambda s: True):
        found = next((s for s in named if test(s)), None)
        if found is not None:
            return found
    raise KeyError(name)


def _menu(node, name, *values):
    """A menu input (a node's mode kept as a socket), set to the first of `values` it offers."""
    socket = _socket(node.inputs, name)
    for value in values:
        try:
            socket.default_value = value
            return
        except (TypeError, ValueError):
            continue
    raise ValueError("%s has no %s among %s" % (node.bl_idname, name, values))


class Builder:
    def __init__(self, name):
        tree = bpy.data.node_groups.get(name)
        if tree is not None and tree.get(BUILD) == BUILD_NUMBER:
            self.tree, self.done = tree, True
            return
        if tree is None:
            tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
        # The nodes are rebuilt; the sockets stay, so tears placed before keep their modifier values.
        tree.nodes.clear()
        self.tree, self.done = tree, False
        self.x = 0
        self.added = []     # (identifier, default) of sockets this build adds to an older group

    def socket(self, name, kind, in_out="INPUT", default=None, low=None):
        item = next((i for i in self.tree.interface.items_tree if getattr(i, "item_type", "") == "SOCKET"
                     and i.name == name and i.in_out == in_out and i.socket_type == kind), None)
        if item is not None:
            return item
        item = self.tree.interface.new_socket(name, in_out=in_out, socket_type=kind)
        if default is not None:
            item.default_value = default
            if in_out == "INPUT":
                self.added.append((item.identifier, default))
        if low is not None:
            item.min_value = low
        return item

    def node(self, idname, **props):
        node = self.tree.nodes.new(idname)
        node.location = (self.x, 0)
        self.x += 200
        for key, value in props.items():
            setattr(node, key, value)
        return node

    def link(self, out, into):
        self.tree.links.new(out, into)

    def finish(self):
        self.tree[BUILD] = BUILD_NUMBER
        if self.added:
            # A tear placed before this socket existed takes its default, not 0.
            from ..core import modifiers
            for obj in bpy.data.objects:
                for modifier in obj.modifiers:
                    if modifier.type == "NODES" and modifier.node_group == self.tree:
                        for identifier, default in self.added:
                            modifiers.set_input(modifier, identifier, default)
        return self.tree


def _skin(b, group_in):
    """The skin: the Face's evaluated mesh, in this object's space, its skin material's faces only."""
    info = b.node("GeometryNodeObjectInfo", transform_space="RELATIVE")
    b.link(_socket(group_in.outputs, "Skin"), _socket(info.inputs, "Object"))
    chosen = b.node("GeometryNodeMaterialSelection")
    b.link(_socket(group_in.outputs, "Skin Material"), _socket(chosen.inputs, "Material"))
    keep = b.node("GeometryNodeSeparateGeometry", domain="FACE")
    b.link(_socket(info.outputs, "Geometry"), _socket(keep.inputs, "Geometry"))
    b.link(_socket(chosen.outputs, "Selection"), _socket(keep.inputs, "Selection"))
    return _socket(keep.outputs, "Selection")


def _on_skin(b, geometry, skin, lift):
    """`geometry` with every point at its nearest skin point plus the skin normal times `lift`; also the normal."""
    near = b.node("GeometryNodeProximity", target_element="FACES")
    b.link(skin, near.inputs[0])
    normal = b.node("GeometryNodeSampleNearestSurface", data_type="FLOAT_VECTOR")
    b.link(skin, _socket(normal.inputs, "Mesh"))
    b.link(_socket(b.node("GeometryNodeInputNormal").outputs, "Normal"), _socket(normal.inputs, "Value", "VECTOR"))
    unit = b.node("ShaderNodeVectorMath", operation="NORMALIZE")
    b.link(_socket(normal.outputs, "Value", "VECTOR"), unit.inputs[0])
    scaled = b.node("ShaderNodeVectorMath", operation="SCALE")
    b.link(_socket(unit.outputs, "Vector"), scaled.inputs[0])
    b.link(lift, _socket(scaled.inputs, "Scale"))
    moved = b.node("ShaderNodeVectorMath", operation="ADD")
    b.link(_socket(near.outputs, "Position"), moved.inputs[0])
    b.link(_socket(scaled.outputs, "Vector"), moved.inputs[1])
    place = b.node("GeometryNodeSetPosition")
    b.link(geometry, _socket(place.inputs, "Geometry"))
    b.link(_socket(moved.outputs, "Vector"), _socket(place.inputs, "Position"))
    return _socket(place.outputs, "Geometry"), _socket(unit.outputs, "Vector")


def hug_group():
    b = Builder(HUG)
    if b.done:
        return b.tree
    b.socket("Geometry", "NodeSocketGeometry")
    b.socket("Skin", "NodeSocketObject")
    b.socket("Skin Material", "NodeSocketMaterial")
    b.socket("Lift", "NodeSocketFloat", default=0.0001)
    b.socket("Geometry", "NodeSocketGeometry", "OUTPUT")
    b.socket("Skin Normal", "NodeSocketVector", "OUTPUT")
    group_in = b.node("NodeGroupInput")
    skin = _skin(b, group_in)
    placed, normal = _on_skin(b, _socket(group_in.outputs, "Geometry"), skin, _socket(group_in.outputs, "Lift"))
    group_out = b.node("NodeGroupOutput")
    b.link(placed, _socket(group_out.inputs, "Geometry"))
    b.link(normal, _socket(group_out.inputs, "Skin Normal"))
    return b.finish()


def _hug(b, group_in, geometry, lift):
    """`geometry` through a `GN_TearSkinHug` node: (the moved geometry, the skin normal field)."""
    node = b.node("GeometryNodeGroup")
    node.node_tree = hug_group()
    b.link(geometry, _socket(node.inputs, "Geometry"))
    for name in ("Skin", "Skin Material"):
        b.link(_socket(group_in.outputs, name), _socket(node.inputs, name))
    b.link(lift, _socket(node.inputs, "Lift"))
    return _socket(node.outputs, "Geometry"), _socket(node.outputs, "Skin Normal")


def _store(b, geometry, name, data_type, domain, value):
    store = b.node("GeometryNodeStoreNamedAttribute", data_type=data_type, domain=domain)
    b.link(geometry, _socket(store.inputs, "Geometry"))
    _socket(store.inputs, "Name").default_value = name
    b.link(value, _socket(store.inputs, "Value", "VECTOR" if data_type in ("FLOAT_VECTOR", "FLOAT2") else "VALUE"))
    return _socket(store.outputs, "Geometry")


def _read(b, name):
    read = b.node("GeometryNodeInputNamedAttribute", data_type="FLOAT")
    _socket(read.inputs, "Name").default_value = name
    return _socket(read.outputs, "Attribute", "VALUE")


def _math(b, operation, a, c=None, clamp=False):
    node = b.node("ShaderNodeMath", operation=operation, use_clamp=clamp)
    for socket, value in ((node.inputs[0], a), (node.inputs[1], c)):
        if value is None:
            continue
        if isinstance(value, float):
            socket.default_value = value
        else:
            b.link(value, socket)
    return node.outputs[0]


def _taper(b, group_in):
    """The section's scale along the path: the point radius times sqrt(t (2 - t)), t the distance from the nearer end
    over `End Taper`, clamped to 1: a quarter circle from 0 at each end to 1. An `End Taper` of 0 is no taper (t = 1),
    not a streak of zero width."""
    along = _socket(b.node("GeometryNodeSplineParameter").outputs, "Length")
    total = _socket(b.node("GeometryNodeSplineLength").outputs, "Length")
    nearer = _math(b, "MINIMUM", along, _math(b, "SUBTRACT", total, along))
    taper = _socket(group_in.outputs, "End Taper")
    t = _math(b, "MAXIMUM", _math(b, "DIVIDE", nearer, taper, clamp=True), _math(b, "LESS_THAN", taper, 1e-6))
    round_end = _math(b, "SQRT", _math(b, "MULTIPLY", t, _math(b, "SUBTRACT", 2.0, t)))
    radius = _socket(b.node("GeometryNodeInputRadius").outputs, "Radius")
    return _math(b, "MULTIPLY", radius, round_end)


def streak_group():
    b = Builder(STREAK)
    if b.done:
        return b.tree
    b.socket("Geometry", "NodeSocketGeometry")
    b.socket("Skin", "NodeSocketObject")
    b.socket("Skin Material", "NodeSocketMaterial")
    b.socket("Material", "NodeSocketMaterial")
    b.socket("Lift", "NodeSocketFloat", default=0.001)
    b.socket("Half Width", "NodeSocketFloat", default=0.0016, low=0.0)
    b.socket("Half Depth", "NodeSocketFloat", default=0.0015, low=0.0)
    b.socket("Sides", "NodeSocketInt", default=12, low=3)
    b.socket("Points", "NodeSocketInt", default=64, low=2)
    b.socket("Smoothing", "NodeSocketInt", default=4, low=0)
    b.socket("End Taper", "NodeSocketFloat", default=0.003, low=0.0)
    b.socket("Hide", "NodeSocketFloat", default=0.0)
    b.socket("Geometry", "NodeSocketGeometry", "OUTPUT")
    group_in = b.node("NodeGroupInput")
    zero = b.node("ShaderNodeValue")
    zero.outputs[0].default_value = 0.0

    resample = b.node("GeometryNodeResampleCurve")
    b.link(_socket(group_in.outputs, "Geometry"), _socket(resample.inputs, "Curve"))
    _menu(resample, "Mode", "Count", "COUNT")
    b.link(_socket(group_in.outputs, "Points"), _socket(resample.inputs, "Count"))
    laid, _normal = _hug(b, group_in, _socket(resample.outputs, "Curve"), zero.outputs[0])
    position = b.node("GeometryNodeInputPosition")
    blur = b.node("GeometryNodeBlurAttribute", data_type="FLOAT_VECTOR")
    b.link(_socket(position.outputs, "Position"), _socket(blur.inputs, "Value", "VECTOR"))
    b.link(_socket(group_in.outputs, "Smoothing"), _socket(blur.inputs, "Iterations"))
    smooth = b.node("GeometryNodeSetPosition")
    b.link(laid, _socket(smooth.inputs, "Geometry"))
    b.link(_socket(blur.outputs, "Value", "VECTOR"), _socket(smooth.inputs, "Position"))
    lifted, normal = _hug(b, group_in, _socket(smooth.outputs, "Geometry"), _socket(group_in.outputs, "Lift"))
    turned = b.node("GeometryNodeSetCurveNormal")
    _menu(turned, "Mode", "Free", "FREE")
    b.link(lifted, _socket(turned.inputs, "Curve"))
    b.link(normal, _socket(turned.inputs, "Normal"))
    along = b.node("GeometryNodeSplineParameter")
    path = _store(b, _socket(turned.outputs, "Curve"), "ww_tear_v", "FLOAT", "POINT", _socket(along.outputs, "Factor"))

    circle = b.node("GeometryNodeCurvePrimitiveCircle", mode="RADIUS")
    b.link(_socket(group_in.outputs, "Sides"), _socket(circle.inputs, "Resolution"))
    _socket(circle.inputs, "Radius").default_value = 1.0
    size = b.node("ShaderNodeCombineXYZ")
    b.link(_socket(group_in.outputs, "Half Width"), _socket(size.inputs, "X"))
    b.link(_socket(group_in.outputs, "Half Depth"), _socket(size.inputs, "Y"))
    _socket(size.inputs, "Z").default_value = 1.0
    shape = b.node("GeometryNodeTransform")
    b.link(_socket(circle.outputs, "Curve"), _socket(shape.inputs, "Geometry"))
    b.link(_socket(size.outputs, "Vector"), _socket(shape.inputs, "Scale"))
    around = b.node("GeometryNodeSplineParameter")
    profile = _store(b, _socket(shape.outputs, "Geometry"), "ww_tear_u", "FLOAT", "POINT",
                     _socket(around.outputs, "Factor"))

    sweep = b.node("GeometryNodeCurveToMesh")
    b.link(path, _socket(sweep.inputs, "Curve"))
    b.link(profile, _socket(sweep.inputs, "Profile Curve"))
    _socket(sweep.inputs, "Fill Caps").default_value = False
    b.link(_taper(b, group_in), _socket(sweep.inputs, "Scale"))
    uv = b.node("ShaderNodeCombineXYZ")
    b.link(_read(b, "ww_tear_u"), _socket(uv.inputs, "X"))
    b.link(_read(b, "ww_tear_v"), _socket(uv.inputs, "Y"))
    mesh = _store(b, _socket(sweep.outputs, "Mesh"), "UV0", "FLOAT2", "CORNER", _socket(uv.outputs, "Vector"))
    for name in ("ww_tear_u", "ww_tear_v"):
        tidy = b.node("GeometryNodeRemoveAttribute")
        b.link(mesh, _socket(tidy.inputs, "Geometry"))
        _socket(tidy.inputs, "Name").default_value = name
        mesh = _socket(tidy.outputs, "Geometry")
    smooth_shade = b.node("GeometryNodeSetShadeSmooth")
    b.link(mesh, smooth_shade.inputs[0])
    paint = b.node("GeometryNodeSetMaterial")
    b.link(smooth_shade.outputs[0], _socket(paint.inputs, "Geometry"))
    b.link(_socket(group_in.outputs, "Material"), _socket(paint.inputs, "Material"))

    hidden = b.node("FunctionNodeCompare", data_type="FLOAT", operation="GREATER_THAN")
    b.link(_socket(group_in.outputs, "Hide"), hidden.inputs[0])
    hidden.inputs[1].default_value = 0.5
    choose = b.node("GeometryNodeSwitch", input_type="GEOMETRY")
    b.link(_socket(hidden.outputs, "Result"), _socket(choose.inputs, "Switch"))
    b.link(_socket(paint.outputs, "Geometry"), _socket(choose.inputs, "False"))
    group_out = b.node("NodeGroupOutput")
    b.link(_socket(choose.outputs, "Output"), _socket(group_out.inputs, "Geometry"))
    return b.finish()
