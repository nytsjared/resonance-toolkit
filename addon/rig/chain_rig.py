"""Rig Selected Chain.

**What it is for:** a tip bone to drag around, with the tongue, tail or tentacle
straightening when the tip is far away and curling as it comes closer to the root, plus a
pole, as the legs and arms have, to control the direction of the curl. So: an **IK chain**
with a tip handle and a pole, which is the arm and leg rig with more links.

    Bone_Other001        parent Bip001Head
    Bone_Other002        parent Bone_Other001
    Bone_Other003        parent Bone_Other002
    Bone_Other004        parent Bone_Other003     IK -> Bone_Other004_IK, 4 links
                                                     pole Bone_Other004_Pole
                                                     use_rotation, no stretch
    Bone_Other004_IK     parent Bip001Head
    Bone_Other004_Pole   parent Bip001Head

Two bones, and nothing on the chain itself: with IK driving, a control per link would do
nothing. `stale` still clears the `_Ctrl` bones an older build may have left.

⚠ **Both new bones are parented ABOVE the chain, never into it.** A target below its own
chain is a dependency cycle, and the settled pose then depends on the frames before it.

⚠ **`use_rotation`, not a Copy Rotation**, for the handle to steer the tip as well as
place it. A constraint on a bone *inside* an IK chain makes the solve history-dependent:
the same target reached from further out and from further in settles in a visibly
different pose, where without such constraints it settles in the same one.

⚠ **`use_stretch` is off.** A bone scaled past 1 inflates every vertex weighted to it,
and the chain should straighten rather than stretch. Dragging the handle in along the
chain bends it more and more while no link scales.

⚠ **The pole is placed on the side the chain already leans to**, half way along and one
span out, and its angle is then **solved, not predicted** -- for the same reason as the
limbs' `rig_generate.fix_pole_angles`. The criterion is that switching the pole on must
not move the chain.

Built on the **generated rig**, on the chain controls, not on the imported armature. The
game bones already follow those controls through the chain bind, so this reaches them the
same way, and the modes can still mute the lot.
"""

import contextlib
import math

import bpy

from . import metarig, skeleton



def selected_chain(context, armature):
    """The chain the user has selected, via `chain_from` below.

    ⚠ **Blender 5.1 has no `Bone.select`.** Selection is gone from the data API
    altogether -- there is no `select` on `Bone`, on `PoseBone` or on the armature -- and
    `context.selected_pose_bones` is the only way to read it. That makes this function
    context-bound and untestable headless, which is why the logic lives in `chain_from`
    and this is only the two lines that touch the context.
    """
    chosen = [b.name for b in (context.selected_pose_bones or [])
              if b.id_data is armature]
    active = context.active_pose_bone
    tip = active.name if active is not None and active.id_data is armature else None
    return chain_from(armature, chosen, tip)


def chain_from(armature, chosen, tip=None):
    """(bone names root first, problem). One of the two is always empty.

    `tip` is the active bone. It is only consulted at a fork, where it says which branch
    the user meant -- which is the whole reason the last bone has to be active.
    """
    if len(chosen) < 2:
        return [], "select at least two bones of the chain"

    picked = set(chosen)
    roots = [n for n in chosen
             if armature.data.bones[n].parent is None
             or armature.data.bones[n].parent.name not in picked]
    if len(roots) != 1:
        return [], ("the selection has %d separate chains; rig one at a time (%s)"
                    % (len(roots), ", ".join(sorted(roots)[:4])))

    order, node = [], roots[0]
    while node is not None:
        order.append(node)
        children = [c.name for c in armature.data.bones[node].children
                    if c.name in picked]
        if len(children) > 1:
            # The active bone settles it: take the branch that leads to the tip.
            toward = [c for c in children if leads_to(armature, c, tip)] if tip else []
            if len(toward) != 1:
                return [], ("%s forks into %s; make the last bone of the chain active so "
                            "it is clear which one you mean"
                            % (node, " and ".join(sorted(children))))
            children = toward
        node = children[0] if children else None

    missed = sorted(picked - set(order))
    if missed:
        return [], ("%d selected bone(s) are not on the chain under %s: %s"
                    % (len(missed), order[0], ", ".join(missed[:4])))
    if tip is not None and tip in picked and order[-1] != tip:
        return [], ("%s is active but %s is the end of the chain; the active bone is the "
                    "one the control follows" % (tip, order[-1]))
    return order, ""


def leads_to(armature, name, tip):
    """Is `tip` at or below `name`?"""
    node = armature.data.bones.get(tip)
    while node is not None:
        if node.name == name:
            return True
        node = node.parent
    return False


def usable(armature, names):
    """The bones in `names` that may not be rigged as a chain (sockets, driven bones):
    everything outside the chain bone collections."""
    grouped = skeleton.classify_all(armature)
    allowed = {n for group in metarig.CHAIN_COLLECTIONS for n in grouped.get(group, ())}
    return [n for n in names if n not in allowed]


def layer_for(layer_collection, collection):
    """The view layer's entry for a collection, wherever it is nested."""
    if layer_collection.collection is collection:
        return layer_collection
    for child in layer_collection.children:
        found = layer_for(child, collection)
        if found is not None:
            return found
    return None


@contextlib.contextmanager
def editable(obj):
    """Make `obj` the active object for the duration, and put everything back after.

    ⚠ Without this, pressing Rig Selected Chain while in **pose mode on the imported
    armature** fails with *"Operator bpy.ops.object.mode_set.poll() Context missing active
    object"*. Two reasons, and headless tests reproduce neither -- there nothing is in pose
    mode and nothing is hidden:

    * `view_layer.objects.active = obj` does not stick when `obj` is not in the view
      layer, which is the case whenever its collection is excluded or it is hidden
    * `mode_set` cannot leave pose mode on one object to enter edit mode on another
    """
    view_layer = bpy.context.view_layer
    was_active = view_layer.objects.active
    was_mode = was_active.mode if was_active is not None else "OBJECT"
    if was_active is not None and was_active.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")

    excluded = []
    for collection in obj.users_collection:
        layer = layer_for(view_layer.layer_collection, collection)
        if layer is not None and layer.exclude:
            layer.exclude = False
            excluded.append(layer)
    was_hidden_viewport = obj.hide_viewport
    obj.hide_viewport = False

    if obj.name not in view_layer.objects:
        for layer in excluded:
            layer.exclude = True
        obj.hide_viewport = was_hidden_viewport
        raise RuntimeError("%s is not in the view layer" % obj.name)

    was_hidden = obj.hide_get()
    obj.hide_set(False)
    view_layer.objects.active = obj
    try:
        yield
    finally:
        if (view_layer.objects.active is not None
                and view_layer.objects.active.mode != "OBJECT"):
            bpy.ops.object.mode_set(mode="OBJECT")
        obj.hide_set(was_hidden)
        obj.hide_viewport = was_hidden_viewport
        for layer in excluded:
            layer.exclude = True
        if was_active is not None and was_active.name in view_layer.objects:
            view_layer.objects.active = was_active
            if was_mode != "OBJECT":
                bpy.ops.object.mode_set(mode=was_mode)


TARGET_SUFFIX = "_IK"
POLE_SUFFIX = "_Pole"
IK_NAME = "WW Chain IK"
CHAIN_COLLECTION = "Chain"

# Named only so that rebuilding over an older chain clears what it left behind.
CONTROL_SUFFIX = "_Ctrl"
FINAL_SUFFIX = "_Final"
COPY_NAME = "WW Chain Copy"
SPREAD_NAME = "WW Chain Spread"
DAMP_NAME = "WW Chain Damp"

# The tip handle, as a fraction of the last link. Big, because it is what you grab.
TARGET_SCALE = 0.5
POLE_SCALE = 0.35
# How far off the chain the pole sits, as a multiple of the chain's own span.
POLE_DISTANCE = 1.0
# When a solved pole angle is close enough, in degrees. Below this the chain has not
# visibly moved; a fine sweep on a hair strand gets down to about 0.07, so asking for
# much less would only spend evaluations refusing to finish.
POLE_TOLERANCE = 0.25


def control_of(name):
    return name + CONTROL_SUFFIX


def final_of(name):
    return name + FINAL_SUFFIX


def target_of(name):
    return name + TARGET_SUFFIX


def pole_of(name):
    return name + POLE_SUFFIX


def stale(names):
    """Everything an earlier build of this chain may have left on the armature."""
    return ([control_of(n) for n in names]
            + [final_of(names[-1]), target_of(names[-1]), pole_of(names[-1])])


def build(rig, names, report=None):
    """An IK chain with a tip handle and a pole, on the chain controls.

    Returns `(tip handle name, problem)`; one of the two is always empty.
    """
    from mathutils import Matrix, Vector

    missing = [n for n in names if n not in rig.pose.bones]
    if missing:
        return "", ("%d bone(s) have no control on %s, so the rig never made one: %s"
                    % (len(missing), rig.name, ", ".join(missing[:4])))

    handle, pole_name, made = target_of(names[-1]), pole_of(names[-1]), []
    try:
        with editable(rig):
            bpy.ops.object.mode_set(mode="EDIT")
            edits = rig.data.edit_bones

            # ⚠ Read the chain's real parent **before** clearing, and step over an
            # earlier build's `_Ctrl`: rebuilding otherwise hangs the chain off a bone
            # that is about to be deleted.
            leftovers = set(stale(names))
            above = edits[names[0]].parent
            while above is not None and above.name in leftovers:
                above = above.parent
            for name in leftovers:
                if name in edits:
                    edits.remove(edits[name])

            first, last = edits[names[0]], edits[names[-1]]
            first.parent = above
            first.use_connect = False
            span = last.tail - first.head

            # The tip handle. ⚠ Parented **above** the chain, never into it -- an IK
            # target below its own chain is a dependency cycle.
            target = edits.new(handle)
            target.head = (0.0, 0.0, 0.0)
            target.tail = (0.0, 1.0, 0.0)
            target.matrix = Matrix.LocRotScale(last.tail, last.matrix.to_quaternion(),
                                               None)
            target.length = max(last.length * TARGET_SCALE, 1e-4)
            target.use_deform = False
            target.parent = above
            target.use_connect = False
            made.append(target.name)

            # The pole, out to the side the chain already leans to, so switching it on
            # moves nothing. ⚠ A dead straight chain has no such side, so fall back to
            # any perpendicular rather than normalising a zero vector.
            middle = edits[names[len(names) // 2]].head - first.head
            lean = middle - span * (middle.dot(span) / max(span.length_squared, 1e-12))
            if lean.length < span.length * 1e-3:
                lean = span.normalized().cross(Vector((0.0, 0.0, 1.0)))
                if lean.length < 1e-4:
                    lean = span.normalized().cross(Vector((1.0, 0.0, 0.0)))
            lean.normalize()

            pole = edits.new(pole_name)
            pole.head = first.head + span * 0.5 + lean * (span.length * POLE_DISTANCE)
            pole.tail = pole.head + lean * (span.length * POLE_SCALE)
            pole.use_deform = False
            pole.parent = above
            pole.use_connect = False
            made.append(pole.name)

            bpy.ops.object.mode_set(mode="OBJECT")
    except RuntimeError as error:
        return "", "could not edit %s: %s" % (rig.name, error)

    for name in names:
        pose = rig.pose.bones[name]
        for constraint in list(pose.constraints):
            if constraint.name in (COPY_NAME, IK_NAME, SPREAD_NAME, DAMP_NAME):
                constraint.driver_remove("influence")
                constraint.driver_remove("mute")
                pose.constraints.remove(constraint)

    ik = rig.pose.bones[names[-1]].constraints.new("IK")
    ik.name = IK_NAME
    ik.target = rig
    ik.subtarget = handle
    ik.chain_count = len(names)
    # ⚠ Never stretch: a bone scaled past 1 inflates every vertex weighted to it. The
    # chain straightens and stops instead.
    ik.use_stretch = False
    # The last link takes the handle's rotation, so the handle steers the tip as well as
    # placing it. ⚠ The IK's own option, not a Copy Rotation: a constraint inside an IK
    # chain makes the solve history-dependent.
    ik.use_rotation = True

    rest = axes(rig, names)
    ik.pole_target = rig
    ik.pole_subtarget = pole_name
    error = solve_pole(rig, ik, names, rest)

    collect(rig, made)
    if report is not None:
        report.note("%d link(s) rigged for the %s chain: %s to drag, %s to aim the "
                    "curl" % (len(names), names[0], handle, pole_name))
        if error > POLE_TOLERANCE:
            report.warn("rig", "%s: the pole moved the chain %.2f deg off its rest "
                               "shape; its angle did not solve"
                        % (pole_name, error))
    return handle, ""


def axes(rig, names):
    """Each link's world Z, which is what a pole angle turns."""
    return [(rig.matrix_world @ rig.pose.bones[n].matrix).col[2].xyz.normalized().copy()
            for n in names]


def apart(a, b):
    return max(math.degrees(x.angle(y)) for x, y in zip(a, b))


def solve_pole(rig, ik, names, rest):
    """Turn the pole until switching it on stops moving the chain.

    The limb poles' criterion, because what Blender measures `pole_angle` from is not what
    it looks like it is: solve for the thing actually wanted -- **the chain must not move**.

    ⚠ But not the limbs' *method*. That measures how far the limb twisted and tries exactly
    that correction each way, which converges in one step only because a limb is two
    bones and its twist maps straight onto the pole angle. On a five-link hair chain the
    one step walks past an angle a fine sweep finds, leaving the chain visibly moved. So:
    a coarse sweep, then downhill.

    Leaves the best angle on `ik` and returns how far, in degrees, the chain is still off.
    """
    from . import rig_generate

    def error_at(angle):
        ik.pole_angle = angle
        rig_generate.flush(rig)
        return apart(rest, axes(rig, names))

    best, best_error = 0.0, None
    for step in range(36):
        angle = math.radians(step * 10.0 - 180.0)
        now = error_at(angle)
        if best_error is None or now < best_error:
            best, best_error = angle, now

    for delta in (5.0, 1.0, 0.2, 0.05):
        while best_error > POLE_TOLERANCE:
            improved = False
            for candidate in (best + math.radians(delta), best - math.radians(delta)):
                now = error_at(candidate)
                if now < best_error - 1e-9:
                    best, best_error, improved = candidate, now, True
            if not improved:
                break
        if best_error <= POLE_TOLERANCE:
            break

    ik.pole_angle = best
    rig_generate.flush(rig)
    return best_error


def collect(rig, made):
    """Put the tip handle and the pole in the Chain bone collection, shown."""
    collection = rig.data.collections_all.get(CHAIN_COLLECTION)
    if collection is None:
        collection = rig.data.collections.new(CHAIN_COLLECTION)
    for name in made:
        bone = rig.data.bones.get(name)
        if bone is not None:
            collection.assign(bone)
            bone.hide = False
    collection.is_visible = True
    return collection


def existing_chains(rig):
    """Chains already built, as {root bone: its tip handle}."""
    found = {}
    for bone in rig.pose.bones:
        ik = next((c for c in bone.constraints if c.name == IK_NAME), None)
        if ik is None:
            continue
        root = bone
        for _ in range(max(ik.chain_count - 1, 0)):
            if root.parent is None:
                break
            root = root.parent
        found[root.name] = ik.subtarget
    return found
