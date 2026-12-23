"""One merged object per emitter for Niagara mesh particles.

The placer makes one object per particle of a version-5 particle list: `<stem>_P<nn>` on its own `_Pivot` empty. Each
object runs its whole geometry-node stack, so a dense emitter costs one stack evaluation per particle per frame. At
the end of a placement run the particles of one renderer are joined into one object:

* Each vertex carries `ww_ParticleMatrix` (FLOAT4X4, POINT): its particle's matrix in the merged object's space (the
  particle's local matrix under the shared pivot), and `ww_ParticleIndex` (INT, POINT).
* A modifier input whose value differs between the particles is written per point (`ww_pm_<modifier>_<input>`) and
  the modifier reads that attribute instead of a single value.
* Particles shown over different frame windows (the notify's keyed visibility) get `ww_ParticleShow` (FLOAT_VECTOR,
  POINT: first shown frame, first hidden frame, 0); the merged object is shown over the union of the windows.
* `GN_ApplyParticleMatrix` ends the stack: positions by `ww_ParticleMatrix`, points outside their window dropped.
* Groups in the stack that read the object's own frame take it from `GN_ParticleSelf` (in the
  compendium): `Self x ww_ParticleMatrix` when the attribute exists, the plain
  Self Object values otherwise, so a single particle object is unchanged.

A renderer whose particles cannot be merged exactly stays one object per particle and the report says why.
Option: `Scene.ww_merge_particles` (on by default); a script's context may set `merge_particles`.
"""

import re

import bpy
import numpy as np
from mathutils import Matrix

from ..core import naming, package

APPLY_GROUP = "GN_ApplyParticleMatrix"
SELF_GROUP = "GN_ParticleSelf"
REL_GROUP = "GN_ParticleRelative"
EACH_SUFFIX = "_Each"                       # `<group>_Each`: the group once per particle (installer item I4)
EACH = ("GN_NiagaraTable",)
SCALE_INPUTS = {"GN_NiagaraTable": ("Scale",)}  # read per point only while uniform and positive (normals stay exact)
GROUPS = (APPLY_GROUP, SELF_GROUP, REL_GROUP) + tuple(g + EACH_SUFFIX for g in EACH)
MARK = "ww_particle_matrix"                 # set by the installer on its groups and on every patched group
MATRIX = "ww_ParticleMatrix"
INDEX = "ww_ParticleIndex"
SHOW = "ww_ParticleShow"
INPUT_PREFIX = "ww_pm_"
OF_PROPERTY = "ww_particle_of"              # build_step: the renderer's stem, shared by its particles
INDEX_PROPERTY = "ww_particle_index"
COUNT_PROPERTY = "ww_particle_count"
MERGED_SUFFIX = "_Particles"
HIDE_PATHS = ("hide_viewport", "hide_render")
CATEGORY = "effect"
# Relative Object Info reads that only take another object's attributes (never its positions): unchanged by a merge.
TABLE_ONLY = ("GN_CT_Layout",)
ATTRIBUTE_TYPES = {"NodeSocketFloat": "FLOAT", "NodeSocketInt": "INT", "NodeSocketBool": "BOOLEAN",
                   "NodeSocketVector": "FLOAT_VECTOR", "NodeSocketColor": "FLOAT_COLOR"}
OBJECT_FLAGS = ("visible_camera", "visible_diffuse", "visible_glossy", "visible_transmission",
                "visible_volume_scatter", "visible_shadow", "is_holdout", "is_shadow_catcher", "pass_index",
                "display_type", "show_in_front", "hide_select", "parent_type", "parent_bone")
OWN_PROPERTIES = (OF_PROPERTY, INDEX_PROPERTY)
EARLIEST = ("ww_delay",)                    # notifies: the step's delay (spawn time included); the merged keeps the least


def enabled(ctx):
    value = getattr(ctx, "merge_particles", None)
    if value is None:
        value = getattr(bpy.context.scene, "ww_merge_particles", True)
    return bool(value)


def remember(ctx, obj, stem, index):
    """build_step: `obj` is particle `index` of the renderer `stem`; merged at the end of the run."""
    obj[OF_PROPERTY] = stem
    obj[INDEX_PROPERTY] = index
    found = getattr(ctx, "particle_objects", None)
    if found is None:
        found = ctx.particle_objects = []
    found.append(obj)


# ---------------------------------------------------------------------- checks

def _fcurves(idblock):
    data = getattr(idblock, "animation_data", None)
    if data is None or data.action is None:
        return []
    from bpy_extras import anim_utils
    bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)
    return list(bag.fcurves) if bag is not None else []


def _keys(curve):
    """A curve's keys as plain values, to compare two particles' curves."""
    return (curve.data_path, curve.array_index, curve.extrapolation, tuple(
        (tuple(p.co), p.interpolation, tuple(p.handle_left), tuple(p.handle_right), p.easing)
        for p in curve.keyframe_points), tuple((m.type, m.mute) for m in curve.modifiers))


def other_keys(obj):
    """The object's keyed channels other than its visibility, as comparable values."""
    return sorted(_keys(c) for c in _fcurves(obj) if c.data_path not in HIDE_PATHS)


def _drivers(idblock):
    data = getattr(idblock, "animation_data", None)
    return list(data.drivers) if data is not None else []


def window(obj):
    """(first shown frame, first hidden frame) from the constant hide keys; (-inf, inf) without keys; None for a
    pattern that is not one window or where viewport and render differ."""
    curves = {c.data_path: c for c in _fcurves(obj) if c.data_path in HIDE_PATHS}
    if not curves:
        if obj.hide_viewport != obj.hide_render:
            return None
        return (np.inf, np.inf) if obj.hide_viewport else (-np.inf, np.inf)    # hidden throughout / shown throughout
    if set(curves) != set(HIDE_PATHS):
        return None
    keys = [[(p.co[0], bool(p.co[1] > 0.5)) for p in c.keyframe_points] for c in
            (curves["hide_viewport"], curves["hide_render"])]
    if keys[0] != keys[1] or any(p.interpolation != "CONSTANT" for c in curves.values() for p in c.keyframe_points):
        return None
    # Constant keys: the state at frame t is the last key at or before t, the first key's before it.
    changes = []
    for frame, hidden in sorted(keys[0]):
        if not changes or changes[-1][1] != hidden:
            changes.append((frame, hidden))
    states = [hidden for _f, hidden in changes]
    if states == [False]:
        return (-np.inf, np.inf)
    if states == [True, False]:
        return (changes[1][0], np.inf)
    if states == [False, True]:
        return (-np.inf, changes[1][0])
    if states == [True, False, True]:
        return (changes[1][0], changes[2][0])
    return None                                 # never shown, or shown more than once


def group_reads(tree, seen=None):
    """[(group name, what)] for nodes in `tree` (nested) that read an object frame: Self Object, Relative Object
    Info, Relative Collection Info."""
    seen = set() if seen is None else seen
    found = []
    if tree is None or tree.name in seen:
        return found
    seen.add(tree.name)
    for node in tree.nodes:
        kind = node.bl_idname
        if kind == "GeometryNodeSelfObject":
            found.append((tree, "Self Object"))
        elif kind == "GeometryNodeObjectInfo" and node.transform_space == "RELATIVE":
            used = [o.name for o in node.outputs if o.is_linked]
            if not (naming.strip_suffix(tree.name) in TABLE_ONLY and used == ["Geometry"]):
                found.append((tree, "Relative Object Info"))
        elif kind == "GeometryNodeCollectionInfo" and node.transform_space == "RELATIVE":
            found.append((tree, "Relative Collection Info"))
        elif kind == "GeometryNodeGroup" and node.node_tree is not None:
            if node.node_tree.get(MARK) and naming.strip_suffix(node.node_tree.name) in (SELF_GROUP, REL_GROUP):
                continue                                    # the installer's own frame groups
            found.extend(group_reads(node.node_tree, seen))
    return found


def _identifiers(group):
    return [(item.name, item.identifier, item.socket_type) for item in group.interface.items_tree
            if getattr(item, "item_type", "") == "SOCKET" and item.in_out == "INPUT"]


def _value(handle):
    value = getattr(handle, "value", None)
    if hasattr(value, "__len__") and not isinstance(value, str):
        return tuple(value)
    return value


def single_only(group, identifier):
    """True when the group consumes its input `identifier` as one value per evaluation (Blender's inferred structure
    type SINGLE on the Group Input socket): an attribute there would not be read per point, silently. GN_NiagaraTable's
    age and block inputs are such inputs (its channels end in single-value transforms)."""
    for node in group.nodes:
        if node.bl_idname != "NodeGroupInput":
            continue
        for socket in node.outputs:
            if socket.identifier == identifier and socket.is_linked \
                    and getattr(socket, "inferred_structure_type", "DYNAMIC") == "SINGLE":
                return True
    return False


def plan_inputs(objs, wrappers=None):
    """([(modifier index, name, identifier, socket type, [value per particle])] differing inputs, {modifier index:
    wrapper group} swaps, reason or None). An input the group uses as one value per object is read per point only
    through the group's `_Each` wrapper (`wrappers`: {group name: wrapper}); the identifier then is the wrapper's."""
    first = objs[0]
    varying = []
    swaps = {}
    for k, modifier in enumerate(first.modifiers):
        others = [o.modifiers[k] for o in objs]
        if any(m.type != modifier.type or m.show_viewport != modifier.show_viewport
               or m.show_render != modifier.show_render for m in others):
            return None, None, "the modifier stacks differ (%s)" % modifier.name
        if modifier.type != "NODES":
            return None, None, "a %s modifier (%s)" % (modifier.type, modifier.name)
        if any(m.node_group != modifier.node_group for m in others):
            return None, None, "%s runs different node groups" % modifier.name
        if modifier.node_group is None:
            continue
        for name, ident, socket in _identifiers(modifier.node_group):
            handles = [getattr(m.properties.inputs, ident, None) for m in others]
            if any(h is None for h in handles) or not hasattr(handles[0], "value"):
                continue                                    # geometry sockets have no value
            kinds = {getattr(h, "type", None) for h in handles}
            if len(kinds) != 1:
                return None, None, "%s: input %s is a value on some particles and an attribute on others" % (
                    modifier.name, name)
            if kinds == {"ATTRIBUTE"}:
                if len({h.attribute_name for h in handles}) != 1:
                    return None, None, "%s: input %s reads different attributes" % (modifier.name, name)
                continue
            values = [_value(h) for h in handles]
            if all(v == values[0] for v in values):
                continue
            if not hasattr(handles[0], "attribute_name") or socket not in ATTRIBUTE_TYPES:
                return None, None, "%s: input %s differs between the particles and cannot be read per point" % (
                    modifier.name, name)
            if single_only(modifier.node_group, ident):
                base = naming.strip_suffix(modifier.node_group.name)
                wrapper = (wrappers or {}).get(base)
                if wrapper is None:
                    return None, None, "%s uses input %s as one value per object (it differs between the " \
                        "particles)%s" % (modifier.node_group.name, name,
                                          "; %s%s is not installed" % (base, EACH_SUFFIX) if base in EACH else "")
                swaps[k] = wrapper
            varying.append((k, name, ident, socket, values))
    for k, wrapper in swaps.items():
        # the wrapper's own identifiers, by name; an input it still reads as one value would not be per point
        ids = {n: (i, t) for n, i, t in _identifiers(wrapper)}
        for row, (kk, name, _ident, socket, values) in enumerate(varying):
            if kk != k:
                continue
            if name not in ids or ids[name][1] != socket or single_only(wrapper, ids[name][0]):
                return None, None, "%s cannot read input %s per particle" % (wrapper.name, name)
            if name in SCALE_INPUTS.get(naming.strip_suffix(first.modifiers[k].node_group.name), ()) and any(
                    min(v) <= 0.0 or max(v) != min(v) for v in values):
                # the source scales by Transform Geometry, which also turns custom normals; the copy's Set Position
                # moves the points only, so a non-uniform or mirrored scale would shade differently
                return None, None, "%s: input %s is non-uniform or mirrored on some particles (the per-point copy "                     "would change their custom normals)" % (first.modifiers[k].node_group.name, name)
            varying[row] = (kk, name, ids[name][0], socket, values)
    return varying, swaps, None


def _props(obj):
    """The object's custom properties as plain values (ID-property arrays and groups compare by value)."""
    out = {}
    for key in obj.keys():
        if key in OWN_PROPERTIES + EARLIEST:
            continue
        value = obj[key]
        for convert in ("to_dict", "to_list"):
            if hasattr(value, convert):
                value = getattr(value, convert)()
                break
        out[key] = value
    return out


def refuse(objs, wrappers=None):
    """Why `objs` (the particles of one renderer) cannot be merged exactly, or None."""
    if len(objs) < 2:
        return "one particle"
    first = objs[0]
    if any(o.type != "MESH" for o in objs):
        return "not all meshes"
    pivot = first.parent
    for obj in objs:
        par = obj.parent
        if (par is None) != (pivot is None):
            return "some particles hang on a pivot, some not"
        if par is not None:
            # The placer's layout: each particle alone on its own `_Pivot`, the pivots at one place.
            if par.type != "EMPTY" or list(par.children) != [obj]:
                return "%s does not hang alone on its own pivot" % obj.name
            if obj.parent_type != "OBJECT" or obj.matrix_parent_inverse != Matrix.Identity(4):
                return "%s has a parent offset" % obj.name
            if par.parent != pivot.parent or par.parent_type != pivot.parent_type \
                    or par.parent_bone != pivot.parent_bone \
                    or par.matrix_parent_inverse != pivot.matrix_parent_inverse \
                    or par.matrix_basis != pivot.matrix_basis:
                return "the particles' pivots differ (%s)" % par.name
            if par.constraints or _fcurves(par) or _drivers(par):
                return "pivot %s is constrained or animated" % par.name
        if obj.constraints or _drivers(obj) or _drivers(obj.data):
            return "%s is constrained or driven" % obj.name
        if _fcurves(obj.data) or obj.data.shape_keys is not None:
            return "%s: its mesh is animated" % obj.name
        if other_keys(obj) != other_keys(first):
            keyed = sorted({c.data_path for c in _fcurves(obj) if c.data_path not in HIDE_PATHS}
                           | {c.data_path for c in _fcurves(first) if c.data_path not in HIDE_PATHS})
            return "%s is keyed differently from the other particles (%s)" % (
                obj.name, ", ".join(p if len(p) < 60 else "..." + p[-57:] for p in keyed[:4]))
        if window(obj) is None:
            return "%s: its visibility keys are not one window" % obj.name
        if len(obj.modifiers) != len(first.modifiers):
            return "the modifier stacks differ"
        if any(getattr(obj, f) != getattr(first, f) for f in OBJECT_FLAGS) or tuple(obj.color) != tuple(first.color):
            return "%s: object settings differ" % obj.name
        mine, theirs = _props(obj), _props(first)
        if mine != theirs:
            return "%s: its custom properties differ (%s)" % (obj.name, ", ".join(sorted(
                k for k in set(mine) | set(theirs) if mine.get(k) != theirs.get(k))))
        if sorted((a.name, a.data_type, a.domain) for a in obj.data.attributes) != \
                sorted((a.name, a.data_type, a.domain) for a in first.data.attributes):
            return "%s: its mesh attributes differ" % obj.name
        if any(a.name.startswith(INPUT_PREFIX) or a.name in (MATRIX, INDEX, SHOW) for a in obj.data.attributes):
            return "%s already carries merge attributes" % obj.name
    for modifier in first.modifiers:
        for tree, what in group_reads(modifier.node_group) if getattr(modifier, "node_group", None) else ():
            if not tree.get(MARK):
                return "%s reads the object's own frame (%s in %s) and is not patched for merged particles " \
                       "(%s)" % (modifier.node_group.name, what, tree.name, package.OLDER_COMPENDIUM)
    _varying, _swaps, why = plan_inputs(objs, wrappers)
    return why


# ---------------------------------------------------------------------- the merge

def _write(mesh, name, data_type, value, domain="POINT"):
    attribute = mesh.attributes.new(name, data_type, domain)
    n = len(attribute.data)
    if data_type == "FLOAT4X4":
        flat = np.array(value, dtype=np.float32).T.reshape(-1)       # Matrix rows -> column-major storage
        attribute.data.foreach_set("value", np.tile(flat, n))
    elif data_type in ("FLOAT_VECTOR",):
        attribute.data.foreach_set("vector", np.tile(np.array(value, dtype=np.float32), n))
    elif data_type == "FLOAT_COLOR":
        attribute.data.foreach_set("color", np.tile(np.array(value, dtype=np.float32), n))
    elif data_type == "INT":
        attribute.data.foreach_set("value", np.full(n, int(value), dtype=np.int32))
    elif data_type == "BOOLEAN":
        attribute.data.foreach_set("value", np.full(n, bool(value), dtype=bool))
    else:
        attribute.data.foreach_set("value", np.full(n, float(value), dtype=np.float32))


def _set_hide_keys(obj, on, off):
    """Replace `obj`'s hide keys by one window [on, off): hidden before, shown, hidden after (constant)."""
    data = obj.animation_data
    if data is not None and data.action is not None:
        for curve in [c for c in _fcurves(obj) if c.data_path in HIDE_PATHS]:
            from bpy_extras import anim_utils
            bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)
            bag.fcurves.remove(curve)
    keys = [(on - 1.0, True), (on, False)] if np.isfinite(on) else [(off - 1.0, False)]
    if np.isfinite(off):
        keys.append((off, True))
    for frame, hidden in keys:
        obj.hide_viewport = obj.hide_render = hidden
        obj.keyframe_insert("hide_viewport", frame=frame)
        obj.keyframe_insert("hide_render", frame=frame)
    for curve in [c for c in _fcurves(obj) if c.data_path in HIDE_PATHS]:
        for point in curve.keyframe_points:
            point.interpolation = "CONSTANT"


def _drop_unused(blocks):
    """Remove each datablock of `blocks` once nothing uses it (no fake user either), in one batch: a removal one by
    one walks the whole file each time."""
    gone = []
    for block in {b.as_pointer(): b for b in blocks}.values():
        try:
            if block.users == 0 and not block.use_fake_user:
                gone.append(block)
        except ReferenceError:
            pass
    if gone:
        bpy.data.batch_remove(gone)


def merge(ctx, objs, apply_group, wrappers=None):
    """Join `objs` (one renderer's particles, checked by `refuse`) into the first; returns it and the note text."""
    state = prepare(objs, wrappers)
    bpy.context.view_layer.update()
    return join(state, apply_group)


def prepare(objs, wrappers=None):
    """`merge`'s first half: the per-particle attributes written and every particle moved to the first one's place.
    Several renderers are prepared before one view layer update (`join` needs it), since each update evaluates the
    whole scene."""
    objs = sorted(objs, key=lambda o: o.get(INDEX_PROPERTY, 0))
    varying, swaps, _why = plan_inputs(objs, wrappers)
    windows = [window(o) for o in objs]
    per_window = len(set(windows)) > 1
    for i, obj in enumerate(objs):
        mesh = obj.data
        _write(mesh, MATRIX, "FLOAT4X4", obj.matrix_basis.copy())
        _write(mesh, INDEX, "INT", obj.get(INDEX_PROPERTY, i))
        if per_window:
            on, off = windows[i]
            _write(mesh, SHOW, "FLOAT_VECTOR", (float(np.clip(on, -3.0e38, 3.0e38)),
                                                float(np.clip(off, -3.0e38, 3.0e38)), 0.0))
        for k, _name, ident, socket, values in varying:
            _write(mesh, "%s%d_%s" % (INPUT_PREFIX, k, ident), ATTRIBUTE_TYPES[socket], values[i])
    first = objs[0]
    for key in EARLIEST:
        values = [o[key] for o in objs if key in o]
        if values:
            first[key] = min(values)
    pivots = [o.parent for o in objs[1:]]
    # The join deletes the other particles but not their meshes, nor the hide-key actions detached below: left
    # alone they stay in the file with no user (about a thousand per Burst01 renderer), and their material
    # slots keep the material copies and images alive past Remove Effects.
    joined_meshes = [o.data for o in objs[1:] if o.data is not None]
    joined_actions = [o.animation_data.action for o in objs[1:]
                      if o.animation_data is not None and o.animation_data.action is not None]
    # Every particle at the first one's place, so the join moves no vertex (the matrix it applies is identity).
    for obj in objs:
        if first.parent is not None and obj.parent != first.parent:
            obj.parent = first.parent
        obj.matrix_parent_inverse = Matrix.Identity(4)
        if obj is first:
            _drop_hide_keys(obj)                    # its other keys (the same on every particle) stay
        elif obj.animation_data is not None:
            obj.animation_data.action = None        # hide keys: rebuilt on the merged object below
        obj.matrix_basis = Matrix.Identity(4)
        # The join reads each object's world matrix, which the view layer update below leaves stale for an object
        # it does not evaluate (a combiner source in a collection hidden at collection level: Daniya's Lingyu
        # hands): the particles' old offsets would be baked into the vertices and applied again by the matrix
        # group. So the world matrix is written here: the shared pivot's, as parent inverse and basis are identity.
        obj.matrix_world = first.parent.matrix_world.copy() if first.parent is not None else Matrix.Identity(4)
        if obj.hide_viewport:                       # each write tags the object for evaluation: only when needed
            obj.hide_viewport = False
        if obj.hide_render:
            obj.hide_render = False
    return {"objs": objs, "first": first, "pivots": pivots, "meshes": joined_meshes, "actions": joined_actions,
            "varying": varying, "swaps": swaps, "windows": windows, "per_window": per_window}


def join(state, apply_group):
    """`merge`'s second half, after the view layer update: the join, the clean-up and the merged object's setup."""
    objs, first, pivots = state["objs"], state["first"], state["pivots"]
    varying, swaps, windows, per_window = state["varying"], state["swaps"], state["windows"], state["per_window"]
    joined_meshes, joined_actions = state["meshes"], state["actions"]
    scene = bpy.context.scene
    view_layer = bpy.context.view_layer
    with bpy.context.temp_override(active_object=first, object=first, selected_objects=objs,
                                   selected_editable_objects=objs, scene=scene, view_layer=view_layer):
        bpy.ops.object.join()                       # no data-API join exists
    for pivot in pivots:
        if pivot is not None and not pivot.children:
            bpy.data.objects.remove(pivot)
    _drop_unused(joined_meshes + joined_actions)
    for k, wrapper in swaps.items():
        _swap_group(first, first.modifiers[k], wrapper)
    for k, _name, ident, _socket, _values in varying:
        handle = getattr(first.modifiers[k].properties.inputs, ident)
        handle.type = "ATTRIBUTE"
        handle.attribute_name = "%s%d_%s" % (INPUT_PREFIX, k, ident)
    modifier = first.modifiers.new(APPLY_GROUP, "NODES")
    modifier.node_group = apply_group
    on = min(w[0] for w in windows)
    off = max(w[1] for w in windows)
    if on == np.inf:
        first.hide_viewport = first.hide_render = True          # every particle hidden throughout
    elif np.isfinite(on) or np.isfinite(off):
        _set_hide_keys(first, on, off)
    found = re.match(r"(.*)_P\d+(.*)$", first.name)
    base, tail = (found.group(1), found.group(2)) if found else (first.name, "")
    first.name = base + MERGED_SUFFIX + tail
    if first.parent is not None:
        first.parent.name = base + MERGED_SUFFIX + "_Pivot" + tail
    first[COUNT_PROPERTY] = len(objs)
    if INDEX_PROPERTY in first:
        del first[INDEX_PROPERTY]
    inputs = ", ".join(sorted({name for _k, name, _i, _s, _v in varying}))
    return first, "%d particles in one object%s%s%s" % (
        len(objs), "; per point: %s" % inputs if inputs else "",
        "; visibility per point" if per_window else "",
        "; %s" % ", ".join(sorted("%s runs %s" % (first.modifiers[k].name, w.name) for k, w in swaps.items()))
        if swaps else "")


def _drop_hide_keys(obj):
    data = obj.animation_data
    if data is None or data.action is None:
        return
    from bpy_extras import anim_utils
    bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)
    for curve in [c for c in bag.fcurves if c.data_path in HIDE_PATHS]:
        bag.fcurves.remove(curve)


def _swap_group(obj, modifier, wrapper):
    """Put `wrapper` (the group's `_Each`) on `modifier`: the input values carried over by name, keyed inputs
    re-pointed to the wrapper's identifiers."""
    old = {name: ident for name, ident, _t in _identifiers(modifier.node_group)}
    values = {}
    for name, ident in old.items():
        handle = getattr(modifier.properties.inputs, ident, None)
        if handle is not None and hasattr(handle, "value"):
            values[name] = (getattr(handle, "type", None), getattr(handle, "attribute_name", None), _value(handle))
    modifier.node_group = wrapper
    new = {name: ident for name, ident, _t in _identifiers(wrapper)}
    for name, (kind, attribute, value) in values.items():
        handle = getattr(modifier.properties.inputs, new.get(name, ""), None)
        if handle is None:
            continue
        handle.value = value
        if kind is not None and hasattr(handle, "type"):
            handle.type = kind
            if kind == "ATTRIBUTE":
                handle.attribute_name = attribute
    prefix = 'modifiers["%s"].properties.inputs.' % modifier.name
    for curve in _fcurves(obj):
        if curve.data_path.startswith(prefix):
            ident, _dot, rest = curve.data_path[len(prefix):].partition(".")
            name = next((n for n, i in old.items() if i == ident), None)
            if name in new:
                curve.data_path = prefix + new[name] + "." + rest


def apply_group(ctx):
    """`GN_ApplyParticleMatrix` (and the frame groups) from the file or the compendium; None when missing."""
    found = getattr(ctx, "particle_merge_groups", None)
    if found is None:
        from ..core import multi
        from ..shading import effect_compendium
        found = {}
        for name in GROUPS:
            group = next((g for g in bpy.data.node_groups if naming.strip_suffix(g.name) == name and g.get(MARK)),
                         None)
            if group is not None:
                found[name] = group
        missing = [n for n in GROUPS if n not in found]
        if missing:
            compendium = effect_compendium.compendium_path(getattr(ctx, "shader_blend", None),
                                                           getattr(ctx, "compendium_blend", None))
            if compendium is not None:
                before = set(bpy.data.node_groups)
                found.update(multi.append_groups(compendium, missing, ctx.report))
                ctx.particle_merge_appended = [g for g in bpy.data.node_groups if g not in before]
        ctx.particle_merge_groups = found
    group = found.get(APPLY_GROUP)
    return group if group is not None and group.get(MARK) else None


def run(ctx):
    """Merge the particles placed in this run, renderer by renderer. Returns the merged objects. The groups the run
    appended and no merge used are removed again (`drop_unused`)."""
    try:
        return _run(ctx)
    finally:
        drop_unused(ctx)


def drop_unused(ctx):
    """Remove the groups `apply_group` appended that nothing uses: the first merge candidate appends every merge group
    (`GN_ApplyParticleMatrix`, `GN_ParticleRelative`, the `_Each` wrappers), and a run whose candidates were all
    refused would leave them as orphans. A later run appends them again."""
    appended = getattr(ctx, "particle_merge_appended", None) or []
    if not appended:
        return
    removed = True
    while removed:                      # a removed group may free the helpers it used
        removed = False
        for group in list(appended):
            try:
                unused = group.users == 0
            except ReferenceError:
                appended.remove(group)
                continue
            if unused:
                appended.remove(group)
                bpy.data.node_groups.remove(group)
                removed = True
    if any(not alive_group(g) for g in (getattr(ctx, "particle_merge_groups", None) or {}).values()):
        ctx.particle_merge_groups = None            # looked up (and appended) again by the next run
    ctx.particle_merge_appended = appended


def alive_group(group):
    try:
        return group.name is not None and bpy.data.node_groups.get(group.name) is group
    except ReferenceError:
        return False


def _run(ctx):
    objs = [o for o in getattr(ctx, "particle_objects", None) or [] if alive(o)]
    ctx.particle_objects = []
    if not objs:
        return []
    groups = {}
    for obj in objs:
        groups.setdefault(obj.get(OF_PROPERTY), []).append(obj)
    if not enabled(ctx):
        return []
    merged, prepared = [], []
    group = None
    wrappers = None
    for stem, members in sorted(groups.items(), key=lambda kv: str(kv[0])):
        if stem is None or len(members) < 2:
            continue
        if wrappers is None:
            apply_group(ctx)                        # loads every merge group the file or the compendium has
            found = getattr(ctx, "particle_merge_groups", None) or {}
            wrappers = {g: found[g + EACH_SUFFIX] for g in EACH
                        if found.get(g + EACH_SUFFIX) is not None and found[g + EACH_SUFFIX].get(MARK)}
        why = refuse(sorted(members, key=lambda o: o.get(INDEX_PROPERTY, 0)), wrappers)
        if why is None and group is None:
            group = apply_group(ctx)
            if group is None:
                ctx.report.warn(CATEGORY, "particle merge: %s is not in the compendium (%s), so "
                                "particles stay one object each" % (APPLY_GROUP, package.OLDER_COMPENDIUM))
                return []
        if why is not None:
            ctx.report.note("effect: %s: %d particles stay one object each: %s"
                            % (stem.split("|")[0], len(members), why))
            continue
        prepared.append(prepare(members, wrappers))
    if prepared:
        bpy.context.view_layer.update()             # once for every renderer, not once per renderer
    for state in prepared:
        obj, line = join(state, group)
        merged.append(obj)
        ctx.report.note("effect: %s: %s" % (obj.name, line))
    return merged


def alive(obj):
    try:
        return obj.name is not None and bpy.data.objects.get(obj.name) is obj
    except ReferenceError:
        return False
