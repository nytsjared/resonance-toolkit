"""Tears on a character's face: a bead at the outer lower-lid corner, a lid tear along the lower lid, and a streak
down the cheek, placed at the 3D cursor by Look > Tears > Place.

Every tear is measured in the eye frame of the eye it goes on: the box of that eye's vertices (u 0 at the inner
corner to 1 at the outer corner, v 0 at the bottom to 1 at the top), seen along the face's forward axis. Sizes follow
the eye-width ratio (the eye's width over 3.33 cm), so a large face gets large tears. The cursor is snapped to the
nearest Face / Eye surface and then onto the frontmost triangle at that spot.

* **Bead.** The export's drop mesh, its seam vertices welded, centred on the snapped cursor a little above the skin,
  turned and sized as `data/tears.json` says. Body: a `WW_CharTranslucent` copy; ring: `GN_Outlines` with a
  `WW_OutlineFlat` copy, then `GN_OutlineNoiseSwell`.
* **Lid tear.** The export's curved eyelid plane on the lower lid of the eye the cursor is nearest to, on a
  `WW_ES_Master` copy with the export's three textures. `GN_TearSkinHug` lays it on the live skin.
* **Down the face.** A Bezier curve from the cursor down to the chin's height (the table's path), or along a stroke
  drawn as an annotation. The curve stays editable; `GN_TearStreak` lays it on the live skin, smooths it and sweeps
  it into the tear. Its UV0 v runs from 0 at the curve's first point to 1 at its last, so its `Reveal` grows it
  downward. With Animate Growth on, `Reveal` is keyed from 0 to 1 over the table's frame count from the current frame.

With Mirror on the same tear is placed on the other eye, at the cursor mirrored across the head's centre plane.
Each tear object is parented to the head bone. On the bead and the lid tear the first modifier, a Mask, removes the
whole tear when its threshold is raised; a driver sets the threshold from the character's Show Bead / Show Lid Tear
switches, so the switches can be keyed. The streak's `Hide` input follows Show Cheek Tear the same way. The lid tear is hidden while Show Bead is on. The bead's ring clocks stop while it is
hidden.
"""

import math

import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

from ..core import naming
from . import tear_assets, tear_streak
from .tear_assets import OWNER, SIDE, TAG, TearError, table

BEAD, LID, CHEEK = "BEAD", "LID", "CHEEK"
KINDS = {BEAD: "bead", LID: "lid", CHEEK: "cheek"}
OBJECT_NAMES = {BEAD: "TearBead", LID: "TearLid", CHEEK: "TearCheek"}
SHOW = {BEAD: "ww_tear_show_bead", LID: "ww_tear_show_lid", CHEEK: "ww_tear_show_cheek"}
MASK, MASK_GROUP = "Tear Visibility", "ww_tear_visible"
MASK_WEIGHT = 0.5             # between the two thresholds the Show driver gives the Mask
SOURCE = "ww_source"            # on a part's material: the material instance it was built from
TEARS_COLLECTION = " Tears"         # `<Char> Tears`, inside the character's `<Char>_Main`
# The face the eye-frame tables were measured on: side = +X, up = +Z, forward = -Y.
REFERENCE_FRAME = Matrix(((1.0, 0.0, 0.0), (0.0, 0.0, -1.0), (0.0, 1.0, 0.0)))


# ---------------------------------------------------------------------- the character's face

def owned(obj, armature):
    """Whether `obj` belongs to the character: parented under its armature, or deformed by it."""
    parent = obj.parent
    while parent is not None:
        if parent is armature:
            return True
        parent = parent.parent
    return any(m.type == "ARMATURE" and m.object is armature for m in obj.modifiers)


def parts(armature):
    """{kind: [objects]} of the character's mesh parts by their material instance (Face, Eye, Hair, Bangs, ...).
    Tears and other helper copies are left out."""
    from ..shading import routing, see_through
    found = {}
    for obj in bpy.data.objects:
        if obj.type != "MESH" or obj.get(TAG) or obj.get(see_through.ROLE):
            continue
        if not owned(obj, armature):
            continue
        material = next((s.material for s in obj.material_slots if s.material is not None), None)
        if material is None:
            continue
        found.setdefault(routing.part_kind(material.get(SOURCE) or material.name), []).append(obj)
    return found


class Face:
    """The character's face as Place measures it: its axes, both eye frames, the surfaces and the chin."""

    def __init__(self, armature, depsgraph):
        found = parts(armature)
        self.face, self.eyes = found.get("Face") or [], found.get("Eye") or []
        if not self.face or not self.eyes:
            raise TearError("%s has no %s part, which Place measures"
                            % (naming.strip_suffix(armature.name), "Face" if not self.face else "Eye"))
        bone = armature.pose.bones.get(table()["head_bone"])
        if bone is None:
            raise TearError("%s has no %s bone to hang the tears on" % (armature.name, table()["head_bone"]))
        self.armature, self.bone = armature, bone
        self.head = armature.matrix_world @ bone.head
        face_points, face_tris = self._mesh(self.face, depsgraph)
        eye_points, eye_tris = self._mesh(self.eyes, depsgraph)
        self.skin = BVHTree.FromPolygons(face_points, face_tris)
        self.surface = BVHTree.FromPolygons(face_points + eye_points,
                                            face_tris + [[i + len(face_points) for i in t] for t in eye_tris])
        self._axes(armature, eye_points)
        self.chin = min(self.up_of(p) for p in face_points)
        self.front = max(self.forward_of(p) for p in face_points + eye_points)
        self.frames = {}
        for side, sign in (("right", -1.0), ("left", 1.0)):
            points = [p for p in eye_points if sign * self.side_of(p) > 0.0]
            if not points:
                raise TearError("the character's %s eye has no vertices" % side)
            across = [abs(self.side_of(p)) for p in points]
            heights = [self.up_of(p) for p in points]
            self.frames[side] = {"sign": sign, "inner": min(across), "outer": max(across),
                                 "bottom": min(heights), "top": max(heights)}

    @staticmethod
    def _mesh(objects, depsgraph):
        """World-space points and triangles of `objects`, deformed by the armature only (their node modifiers, the
        outline shell among them, are off while they are read)."""
        points, tris = [], []
        switched = []
        for obj in objects:
            for modifier in obj.modifiers:
                if modifier.type != "ARMATURE" and modifier.show_viewport:
                    modifier.show_viewport = False
                    switched.append(modifier)
        try:
            depsgraph.update()
            for obj in objects:
                evaluated = obj.evaluated_get(depsgraph)
                data = evaluated.to_mesh()
                matrix = evaluated.matrix_world
                start = len(points)
                points.extend(matrix @ v.co for v in data.vertices)
                data.calc_loop_triangles()
                tris.extend([start + i for i in t.vertices] for t in data.loop_triangles)
                evaluated.to_mesh_clear()
        finally:
            for modifier in switched:
                modifier.show_viewport = True
            if switched:
                depsgraph.update()
        return points, tris

    def _axes(self, armature, eye_points):
        """Side (toward the character's left), up and forward (out of the face), from the two eyes' centres."""
        rotation = armature.matrix_world.to_3x3().normalized()
        side0, up0 = rotation @ Vector((1.0, 0.0, 0.0)), rotation @ Vector((0.0, 0.0, 1.0))
        left = [p for p in eye_points if (p - self.head).dot(side0) > 0.0]
        right = [p for p in eye_points if (p - self.head).dot(side0) <= 0.0]
        if not left or not right:
            raise TearError("the Eye part does not have an eye on each side of the head")
        centre_left = sum(left, Vector()) / len(left)
        centre_right = sum(right, Vector()) / len(right)
        self.side = (centre_left - centre_right).normalized()
        self.up = (up0 - self.side * up0.dot(self.side)).normalized()
        self.forward = self.side.cross(self.up)
        if ((centre_left + centre_right) / 2.0 - self.head).dot(self.forward) < 0.0:
            raise TearError("the eyes are behind the head bone: the face does not look along the armature's -Y")
        self.frame = Matrix((self.side, self.up, self.forward)).transposed()

    # coordinates in the head's frame
    def side_of(self, p):
        return (p - self.head).dot(self.side)

    def up_of(self, p):
        return (p - self.head).dot(self.up)

    def forward_of(self, p):
        return (p - self.head).dot(self.forward)

    def ratio(self, side):
        frame = self.frames[side]
        return (frame["outer"] - frame["inner"]) / table()["eye_width"]

    def height(self, side):
        frame = self.frames[side]
        return frame["top"] - frame["bottom"]

    def nearest_side(self, point):
        def distance(side):
            f = self.frames[side]
            centre = f["sign"] * (f["inner"] + f["outer"]) / 2.0, (f["bottom"] + f["top"]) / 2.0
            return math.hypot(self.side_of(point) - centre[0], self.up_of(point) - centre[1])
        return min(self.frames, key=distance)

    def outward(self, side):
        """Away from the nose on that eye."""
        return self.side * self.frames[side]["sign"]

    def frontmost(self, across, height):
        """The frontmost Face / Eye point at (side, up) in the head's frame, or None."""
        origin = self.head + self.side * across + self.up * height + self.forward * (self.front + 0.1)
        hit, _normal, _index, _distance = self.surface.ray_cast(origin, -self.forward, 1.0)
        return hit

    def snap(self, point):
        """`point` moved straight back onto the frontmost Face / Eye triangle at its own place on the face (the depth the
        tear offsets are measured from); when nothing is there, onto the nearest surface point and its front."""
        hit = self.frontmost(self.side_of(point), self.up_of(point))
        if hit is not None:
            return hit
        nearest, _normal, _index, _distance = self.surface.find_nearest(point)
        if nearest is None:
            raise TearError("the cursor is nowhere near the face")
        return self.frontmost(self.side_of(nearest), self.up_of(nearest)) or nearest

    def from_eye(self, side, u, v):
        """The frontmost surface point at (u, v) of that eye's frame, or None."""
        f = self.frames[side]
        across = f["sign"] * (f["inner"] + u * (f["outer"] - f["inner"]))
        return self.frontmost(across, f["bottom"] + v * (f["top"] - f["bottom"]))

    def mirrored(self, point):
        return point - self.side * (2.0 * self.side_of(point))

    def on_skin(self, point, lift):
        """The nearest skin point, lifted along its outward normal."""
        nearest, normal, _index, _distance = self.skin.find_nearest(point)
        if nearest is None:
            return point
        normal = normal.normalized()
        if normal.dot(nearest - self.head) < 0.0:
            normal = -normal
        return nearest + normal * lift

    def turned(self, rows):
        """A rotation written for the reference face, turned onto this face's axes."""
        return self.frame @ REFERENCE_FRAME.transposed() @ Matrix(rows)


# ---------------------------------------------------------------------- objects

def object_name(character, kind, side):
    return "%s_%s_%s" % (character, OBJECT_NAMES[kind], "R" if side == "right" else "L")


def remove_existing(name):
    """An earlier tear of that name goes, with its mesh or curve, and so does a face-shadow caster an earlier version
    of the add-on made for it (tears cast no shadow)."""
    for each in (name + "_FS", name):
        obj = bpy.data.objects.get(each)
        if obj is None:
            continue
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if isinstance(data, bpy.types.Mesh) and data.users == 0:
            bpy.data.meshes.remove(data)
        elif isinstance(data, bpy.types.Curve) and data.users == 0:
            bpy.data.curves.remove(data)


def attach(obj, armature, bone, world):
    """Parent to the head bone, keeping `world` as the object's world matrix."""
    obj.parent = armature
    obj.parent_type = "BONE"
    obj.parent_bone = bone.name
    obj.matrix_parent_inverse = Matrix.Identity(4)
    obj.matrix_basis = Matrix.Identity(4)
    bpy.context.view_layer.update()
    obj.matrix_basis = obj.matrix_world.inverted() @ world
    bpy.context.view_layer.update()


def home_collection(armature, scene, character):
    """`<Char> Tears` inside the character's `<Char>_Main`, made on the first Place and reused after. Without a
    `<Char>_Main` it goes inside the armature's own collection, and failing that the scene's."""
    from ..importer import finish
    inside = list(scene.collection.children_recursive)
    parent = naming.find(inside, character + finish.MAIN_SUFFIX) \
        or next((c for c in armature.users_collection if c in inside), scene.collection)
    wanted = character + TEARS_COLLECTION
    found = naming.find(parent.children, wanted)
    if found is None:
        found = bpy.data.collections.new(wanted)
        parent.children.link(found)
    return found


def tag(obj, kind, side, armature):
    obj[TAG] = KINDS[kind]
    obj[SIDE] = side
    obj[OWNER] = armature.name
    obj.visible_shadow = False


def show_variable(driver, name, armature, prop):
    variable = driver.variables.new()
    variable.name = name
    variable.type = "SINGLE_PROP"
    target = variable.targets[0]
    target.id_type = "OBJECT"
    target.id = armature
    target.data_path = prop


def visibility(obj, kind, armature):
    """A Mask modifier first in the stack, with every vertex in its group at half weight. Its threshold follows the
    character's Show switch through a driver: 0 keeps the tear, 1 removes all of it (the lid tear is also removed while
    the bead shows). A driven value makes Blender evaluate the mesh again; a driven on/off switch would not."""
    group = obj.vertex_groups.get(MASK_GROUP) or obj.vertex_groups.new(name=MASK_GROUP)
    group.add(range(len(obj.data.vertices)), MASK_WEIGHT, "REPLACE")
    modifier = obj.modifiers.get(MASK) or obj.modifiers.new(MASK, "MASK")
    modifier.mode = "VERTEX_GROUP"
    modifier.vertex_group = MASK_GROUP
    modifier.invert_vertex_group = False
    modifier.show_viewport = modifier.show_render = True
    if obj.modifiers.find(MASK) > 0:
        obj.modifiers.move(obj.modifiers.find(MASK), 0)
    for path in ("show_viewport", "show_render", "threshold"):
        modifier.driver_remove(path)
    driver = modifier.driver_add("threshold").driver
    driver.type = "SCRIPTED"
    show_variable(driver, "shown", armature, SHOW[kind])
    if kind == LID:
        show_variable(driver, "bead", armature, SHOW[BEAD])
    driver.expression = "1 - shown * (1 - bead)" if kind == LID else "1 - shown"


def streak_visibility(obj, modifier, armature):
    """The streak's `Hide` input follows Show Cheek Tear through a driver: 0 keeps it, 1 leaves nothing."""
    from ..core import modifiers
    path = modifiers.input_path(modifier, modifiers.input_identifiers(modifier.node_group)["Hide"])
    obj.driver_remove(path)
    driver = obj.driver_add(path).driver
    driver.type = "SCRIPTED"
    show_variable(driver, "shown", armature, SHOW[CHEEK])
    driver.expression = "1 - shown"


def skin_inputs(face):
    """The Face object the tears lie on and its skin material (the outline shell carries another)."""
    skin = face.face[0]
    material = next((s.material for s in skin.material_slots if s.material is not None), None)
    return skin, material


def hug(ctx, obj, face, lift):
    """`GN_TearSkinHug` after the visibility Mask: every vertex on the live skin, `lift` above it."""
    from ..core import modifiers
    modifier = tear_assets.node_modifier(obj, tear_streak.hug_group())
    skin, material = skin_inputs(face)
    ids = modifiers.input_identifiers(modifier.node_group)
    modifiers.set_input(modifier, ids["Skin"], skin)
    modifiers.set_input(modifier, ids["Skin Material"], material)
    modifiers.set_input(modifier, ids["Lift"], lift)
    if material is None:
        ctx.report.warn("effect", "tears: %s has no material to tell its skin from its outline" % skin.name)
    return modifier


def gate_time(obj, armature):
    """The bead's clocks (its outline's and swell's `Time`, where the scene frame drives them) run only while Show Bead
    is on; hidden, they hold at 0."""
    from ..shading import outlines
    gated = 0
    for curve in list(obj.animation_data.drivers if obj.animation_data else ()):
        driver = curve.driver
        if driver.expression != outlines.TIME_EXPRESSION:
            continue
        show_variable(driver, "shown", armature, SHOW[BEAD])
        driver.expression = "(%s) * shown" % outlines.TIME_EXPRESSION
        gated += 1
    return gated


# ---------------------------------------------------------------------- the three tears

def place_bead(ctx, face, side, point, materials):
    spec = table()["bead"]
    r = face.ratio(side)
    character = ctx.character
    name = object_name(character, BEAD, side)
    remove_existing(name)
    obj = tear_assets.mesh(ctx, spec["mesh"], name)
    before, after = tear_assets.weld(obj, spec["weld"])
    data = obj.data
    data.materials.clear()
    data.materials.append(materials["drop"])
    for polygon in data.polygons:
        polygon.material_index = 0
        polygon.use_smooth = True
    ctx.home.objects.link(obj)
    centre = point + face.forward * (spec["above_skin"] * r)
    world = Matrix.Translation(centre) @ face.turned(spec["rotation"][side]).to_4x4() \
        @ Matrix.Diagonal([s * r for s in spec["scale"]] + [1.0])
    attach(obj, face.armature, face.bone, world)
    tag(obj, BEAD, side, face.armature)
    tear_assets.light_vectors(ctx, obj, face.face[0])
    outline(ctx, obj, materials)
    visibility(obj, BEAD, face.armature)
    gate_time(obj, face.armature)
    ctx.report.note("tears: %s at %s, eye ratio %.3f, %d -> %d vertices after the weld"
                    % (obj.name, tuple(round(c, 5) for c in centre), r, before, after))
    return obj


def outline(ctx, obj, materials):
    """The bead's ring: `GN_Outlines` on the body with the ring copy, then the swell."""
    from ..shading import outlines
    spec = table()["bead"]
    found = tear_assets.ensure(ctx, groups=(spec["outline"]["group"], spec["swell"]["group"]))
    modifier = tear_assets.node_modifier(obj, found[spec["outline"]["group"]], outlines.MODIFIER_NAME)
    values = dict(spec["outline"]["values"])
    has_colour = obj.data.attributes.get(values["Color Attribute"]) is not None
    if not has_colour:
        for name in spec["outline"]["needs_colour"]:
            values[name] = False
        ctx.report.warn("modifier", "tears: %s has no %s colours, so the ring's width and curvature switches are off"
                        % (obj.name, values["Color Attribute"]))
    width, height = outlines.view_size(ctx.scene)
    values.update({"Main Material": materials["drop"], "Outline Material": materials["ring"],
                   "ViewSizeX": width, "ViewSizeY": height})
    group = modifier.node_group
    for item in group.interface.items_tree:
        if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT" and item.name.startswith("Use") \
                and item.name not in values:
            values[item.name] = False if item.socket_type == "NodeSocketBool" else 0.0
    tear_assets.set_inputs(ctx, modifier, values)
    outlines.view_width_on(materials["ring"], ctx.shader_blend)
    outlines.write_view(ctx.scene)
    swell = tear_assets.node_modifier(obj, found[spec["swell"]["group"]])
    noise = tear_assets.texture(ctx, spec["swell"]["noise"], "Non-Color")
    swell_values = dict(spec["swell"]["values"], **{"Outline Material": materials["ring"]})
    if noise is None:
        ctx.report.warn("texture", "tears: %s is not in the export, the ring's swell reads no noise: run Essentials > "
                                   "Shader assets" % spec["swell"]["noise"].rsplit("/", 1)[-1])
    else:
        swell_values["WPO_NoiseTex"] = noise
    tear_assets.set_inputs(ctx, swell, swell_values)
    outlines.sync_time(obj, ctx.scene)


def place_lid(ctx, face, side, materials):
    spec = table()["lid"]
    r, h = face.ratio(side), face.height(side)
    target = face.from_eye(side, spec["u"], spec["v"])
    if target is None:
        raise TearError("no skin under the lower lid of the %s eye" % side)
    attach_point = target + face.forward * (spec["above_skin"] * r) + face.up * (spec["lift"] * h)
    name = object_name(ctx.character, LID, side)
    remove_existing(name)
    obj = tear_assets.mesh(ctx, spec["mesh"], name)
    data = obj.data
    data.materials.clear()
    data.materials.append(materials["lid"])
    for polygon in data.polygons:
        polygon.material_index = 0
    if data.uv_layers.get(spec["uv"]) is None:
        ctx.report.warn("texture", "tears: %s has no UV map %s" % (obj.name, spec["uv"]))
    ctx.home.objects.link(obj)
    # The table's axes and scale are written for the raw file coordinates; the import scaled them by 0.01 and turned
    # Y around. The mesh runs from Y +9 to -106 in the file, so its imported Y reaching further on + says it was turned.
    ys = [v.co.y for v in data.vertices]
    flipped = max(ys) > -min(ys)
    to_raw = Matrix.Diagonal((100.0, -100.0 if flipped else 100.0, 100.0, 1.0))
    axes = spec["axes"][side]
    rows = [[axes["X"][i], axes["Y"][i], axes["Z"][i]] for i in range(3)]
    sx, sy, sz = spec["mesh_scale"]
    mirror = -1.0 if side == "right" else 1.0   # the right eye's plane mirrored along its length
    world = Matrix.Translation(attach_point) @ face.turned(rows).to_4x4() \
        @ Matrix.Diagonal((sx * r, mirror * sy * r, sz * r, 1.0)) @ Matrix.Translation(spec["pivot"]) @ to_raw
    if side == "right":
        world = Matrix.Translation(-face.outward(side) * (spec["inward_shift_right"] * r)) @ world
    # Its size and turn go into the mesh, so the object is unscaled and the skin hug's lift is in metres.
    shape = world.to_3x3()
    data.transform(shape.to_4x4())
    if shape.determinant() < 0.0:
        data.flip_normals()
    data.update()
    attach(obj, face.armature, face.bone, Matrix.Translation(world.translation))
    tag(obj, LID, side, face.armature)
    visibility(obj, LID, face.armature)
    hug(ctx, obj, face, spec["above_skin"] * r)
    ctx.report.note("tears: %s at %s, eye ratio %.3f, lift %.5f m" % (obj.name, tuple(round(c, 5) for c in attach_point),
                                                                      r, spec["lift"] * h))
    return obj


def cheek_path(face, side, start):
    """The streak's points: the table's path from `start`, scaled by the eye ratio, its last part cut and carried on
    straight down to the chin's height, spaced evenly, then every point snapped to the skin."""
    spec = table()["cheek"]
    r = face.ratio(side)
    out, up, forward = face.outward(side), face.up, face.forward
    base = [start + (out * o + up * u + forward * f) * r for o, u, f in spec["path"]]
    tail = base[-1] - base[-4]
    tail -= out * (tail.dot(out) * (1.0 - spec["tail_bend"]))
    tail.normalize()
    start_height = face.up_of(start)
    end_height = start_height - spec["end_fraction"] * (start_height - face.chin)
    drop = -tail.dot(up)
    length = (face.up_of(base[-1]) - end_height) / drop if drop > 1e-6 else 0.0
    count = spec["extension_points"]
    if length > 0.0:
        base += [base[-1] + tail * (length * k / count) for k in range(1, count + 1)]
    lengths = [0.0]
    for a, b in zip(base, base[1:]):
        lengths.append(lengths[-1] + (b - a).length)
    points = []
    for k in range(spec["points"]):
        at = lengths[-1] * k / (spec["points"] - 1)
        i = max(j for j in range(len(lengths)) if lengths[j] <= at + 1e-12)
        i = min(i, len(base) - 2)
        span = lengths[i + 1] - lengths[i]
        t = (at - lengths[i]) / span if span > 0.0 else 0.0
        points.append(base[i].lerp(base[i + 1], t))
    return [face.on_skin(p, spec["above_skin"]) for p in points], length > 0.0


def control_points(points, count):
    """`count` points spaced evenly along the polyline `points`, its ends kept."""
    lengths = [0.0]
    for a, b in zip(points, points[1:]):
        lengths.append(lengths[-1] + (b - a).length)
    if lengths[-1] <= 0.0 or count < 2:
        return [points[0], points[-1]]
    found = []
    for k in range(count):
        at = lengths[-1] * k / (count - 1)
        i = min(max(j for j in range(len(lengths)) if lengths[j] <= at + 1e-12), len(points) - 2)
        span = lengths[i + 1] - lengths[i]
        found.append(points[i].lerp(points[i + 1], (at - lengths[i]) / span if span > 0.0 else 0.0))
    return found


def streak_curve(name, points):
    """A 3D Bezier curve through `points` with automatic handles, its origin at the first point."""
    data = bpy.data.curves.new(name, "CURVE")
    data.dimensions = "3D"
    data.resolution_u = 12
    spline = data.splines.new("BEZIER")
    spline.bezier_points.add(len(points) - 1)
    for point, at in zip(spline.bezier_points, points):
        point.co = at - points[0]
        point.handle_left_type = point.handle_right_type = "AUTO"
    return data


def place_cheek(ctx, face, side, points, materials):
    """The streak along `points` (world space, from the lid down): a curve the user can edit, laid on the skin and
    swept into the tear by `GN_TearStreak`. The streak always lies on the skin, so a control point pulled away from
    the face moves it less than the point moved."""
    from ..core import modifiers
    spec = table()["cheek"]
    r = face.ratio(side)
    name = object_name(ctx.character, CHEEK, side)
    remove_existing(name)
    data = streak_curve(name, points)
    data.materials.append(materials["cheek"])
    obj = bpy.data.objects.new(name, data)
    ctx.home.objects.link(obj)
    attach(obj, face.armature, face.bone, Matrix.Translation(points[0]))
    tag(obj, CHEEK, side, face.armature)
    modifier = tear_assets.node_modifier(obj, tear_streak.streak_group())
    skin, material = skin_inputs(face)
    ids = modifiers.input_identifiers(modifier.node_group)
    for key, value in (("Skin", skin), ("Skin Material", material), ("Material", materials["cheek"]),
                       ("Lift", spec["above_skin"] * r),
                       ("Half Width", spec["section"][0] / 2.0 * spec["width"] * r),
                       ("Half Depth", spec["section"][1] / 2.0 * spec["width"] * r),
                       ("Sides", spec["sides"]), ("Points", spec["curve_points"]),
                       ("Smoothing", spec["smoothing"]), ("End Taper", spec["end_taper"] * r)):
        modifiers.set_input(modifier, ids[key], value)
    if material is None:
        ctx.report.warn("effect", "tears: %s has no material to tell its skin from its outline" % skin.name)
    streak_visibility(obj, modifier, face.armature)
    tear_assets.light_vectors(ctx, obj, face.face[0])
    length = sum((b - a).length for a, b in zip(points, points[1:]))
    ctx.report.note("tears: %s, %d control points, %.4f m long, eye ratio %.3f" % (obj.name, len(points), length, r))
    return obj


def default_streak(ctx, face, side, start):
    """The table's path from `start`, as the curve's control points."""
    points, reached = cheek_path(face, side, start)
    if not reached:
        ctx.report.warn("effect", "tears: the %s cheek path does not go down at its end, so it stops short of the "
                                  "chin's height" % side)
    return control_points(points, table()["cheek"]["control_points"])


def steady(points, half):
    """`points` averaged over `half` neighbours each side (fewer near the ends, the ends kept), twice: a hand's
    wobble goes, the stroke's run stays."""
    for _pass in range(2):
        out = []
        for i in range(len(points)):
            reach = min(half, i, len(points) - 1 - i)
            window = points[i - reach:i + reach + 1]
            out.append(sum(window, Vector()) / len(window))
        points = out
    return points


def drawn_streak(face, stroke):
    """A drawn stroke (world points) as control points: from its upper end down, spaced evenly, steadied, moved
    straight back onto the face."""
    if face.up_of(stroke[0]) < face.up_of(stroke[-1]):
        stroke = list(reversed(stroke))
    spec = table()["cheek"]
    even = steady(control_points(stroke, spec["stroke_samples"]), spec["stroke_steady"])
    # Straight back onto the face, as the cursor is: a stroke drawn in front of a receding jaw keeps its height. A
    # point with no face behind it goes to the nearest face point, so a stroke that leaves the face ends at its edge.
    return [face.snap(p) for p in control_points(even, spec["drawn_control_points"])]


def growth(ctx, material, animate, frame):
    """`Use Reveal` and `Reveal` on the streak's material: keyed from 0 to 1 over the table's frames from `frame`, or
    off and fully shown."""
    spec, node_name = table()["cheek"], table()["translucent"]["colour_node"]
    node = material.node_tree.nodes.get(node_name)
    names = ("Use Reveal", "Reveal", "Reveal Softness")
    if node is None or any(node.inputs.get(n) is None for n in names):
        ctx.report.warn("effect", "tears: %s has no reveal inputs, the streak shows whole" % material.name)
        return False
    reveal = node.inputs["Reveal"]
    tree = material.node_tree
    if tree.animation_data is not None and tree.animation_data.action is not None:
        path = reveal.path_from_id("default_value")
        for frame_key in [k.co.x for c in _curves(tree) if c.data_path == path for k in c.keyframe_points]:
            reveal.keyframe_delete("default_value", frame=frame_key)
    node.inputs["Use Reveal"].default_value = bool(animate)
    node.inputs["Reveal Softness"].default_value = spec["reveal_softness"]
    if not animate:
        reveal.default_value = 1.0
        return True
    reveal.default_value = 0.0
    reveal.keyframe_insert("default_value", frame=frame)
    reveal.default_value = 1.0
    reveal.keyframe_insert("default_value", frame=frame + spec["growth_frames"])
    return True


def _curves(tree):
    """The F-curves of a node tree's action, through its slot's channel bag."""
    action = tree.animation_data.action
    slot = tree.animation_data.action_slot
    from bpy_extras import anim_utils
    bag = anim_utils.action_get_channelbag_for_slot(action, slot) if slot is not None else None
    return list(bag.fcurves) if bag is not None else []


# ---------------------------------------------------------------------- Place

def materials_for(ctx, kind):
    """The character's tear materials the kind needs, made once per character."""
    spec = table()
    character = ctx.character
    if kind == LID:
        template = tear_assets.ensure(ctx, materials=(spec["lid"]["material"],))[spec["lid"]["material"]]
        return {"lid": tear_assets.lid(ctx, character + "_Tear_Lid", template)}
    names = [spec["translucent"]["material"]] + ([spec["bead"]["ring"]["material"]] if kind == BEAD else [])
    found = tear_assets.ensure(ctx, materials=names)
    template = found[spec["translucent"]["material"]]
    if kind == CHEEK:
        return {"cheek": tear_assets.translucent(ctx, character + "_Tear_Cheek", template)}
    return {"drop": tear_assets.translucent(ctx, character + "_Tear_Drop", template),
            "ring": tear_assets.ring(ctx, character + "_Tear_Ring", found[spec["bead"]["ring"]["material"]])}


def place(ctx, armature, kind, cursor, mirror=True, animate=True, frame=None, stroke=None):
    """Build the tear `kind` at `cursor` (world space) on `armature`'s face, and on the other eye with `mirror`. For
    the streak, `stroke` (world points, as drawn) gives its path instead of the table's; `cursor` is then unused.
    `ctx` needs report, scene, export_root, shader_blend and compendium_blend. Returns the objects made."""
    from ..core import multi
    ctx.character = multi.character_of(armature) or naming.strip_suffix(armature.name)
    ctx.home = home_collection(armature, ctx.scene, ctx.character)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    face = Face(armature, depsgraph)
    if stroke is not None:
        stroke = [Vector(p) for p in stroke]
        if len(stroke) < 2:
            raise TearError("the drawn stroke has fewer than two points")
        kind, cursor = CHEEK, stroke[0]
    point = face.snap(Vector(cursor))
    side = face.nearest_side(point)
    spots = [(side, point, stroke)]
    if mirror:
        other = "left" if side == "right" else "right"
        spots.append((other, face.snap(face.mirrored(point)),
                      [face.mirrored(p) for p in stroke] if stroke is not None else None))
    materials = materials_for(ctx, kind)
    made = []
    for each_side, spot, drawn in spots:
        if kind == BEAD:
            made.append(place_bead(ctx, face, each_side, spot, materials))
        elif kind == LID:
            made.append(place_lid(ctx, face, each_side, materials))
        else:
            points = drawn_streak(face, drawn) if drawn is not None else default_streak(ctx, face, each_side, spot)
            made.append(place_cheek(ctx, face, each_side, points, materials))
    if kind == CHEEK:
        growth(ctx, materials["cheek"], animate, ctx.scene.frame_current if frame is None else frame)
    setattr(armature, SHOW[kind], True)
    # The visibility drivers are new and read the armature's Show switch: evaluate the scene now so they take effect
    # before anything reads it.
    armature.update_tag()
    bpy.context.view_layer.update()
    bpy.context.evaluated_depsgraph_get().update()
    return made


def annotation_stroke(scene):
    """The last stroke of the scene's active annotation layer, as world points, or None."""
    notes = getattr(scene, "annotation", None)
    layer = None
    if notes is not None and len(notes.layers):
        index = getattr(notes.layers, "active_index", -1)
        layer = notes.layers[index] if 0 <= index < len(notes.layers) else notes.layers[-1]
    if layer is None or not len(layer.frames):
        return None
    frame = layer.active_frame
    if frame is None:      # not yet set when the frame was made from a script: the last one up to the current frame
        frames = sorted(layer.frames, key=lambda f: f.frame_number)
        frame = next((f for f in reversed(frames) if f.frame_number <= scene.frame_current), frames[-1])
    if not len(frame.strokes):
        return None
    return [Vector(p.co) for p in frame.strokes[-1].points]


show_updates = [0]              # how often a Show switch's update ran (read by the test)


def show_changed(armature, _context):
    """A Show switch changed: the tears' drivers read the armature, so Blender has to evaluate it again."""
    show_updates[0] += 1
    armature.update_tag()


def tears_of(armature, kind=None):
    return [o for o in bpy.data.objects if o.get(OWNER) == armature.name and o.get(TAG)
            and (kind is None or o.get(TAG) == KINDS[kind])]
