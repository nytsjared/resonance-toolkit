"""The depth-test-off front layer: effects the game draws without a depth test, rendered on a view layer of their own
and laid over the image.

Rule `depth_test_off_front_layer`:

* `mark` (fill time, from `depth_mp.after_images`) -- the master JSON's `bDisableDepthTest` (the master alone decides: an MI
  cannot override it): `ww_depth_test_off` = 1 and `ww_front_class` on the copy, "B" when the master has
  `bEnableSeparateTranslucency` false (drawn before DOF in the game), else "A". `[depth_test_front_layer]` once per copy;
  class B also `[front_layer_no_dof]` (the front layer has no DOF). A row with the rule `front_class_from_chain`
  (`M_AdvancedEffect_Depth_S`) resolves `bEnableSeparateTranslucency` leaf -> parents -> master instead
  (`separate_translucency`): an instance that overrides it to true is class A.
* `route` (after placement: `placer.add_objects`, `placer.place_cues_later` and `notifies.run`) -- every placed mesh
  with such a slot is moved into its class's collection (`CLASS_COLLECTION`; both are `WW_AlwaysFront`, class B has
  no collection of its own) and
  unlinked from every other; it keeps `ww_home` (the collection it was placed for), so a re-run or Remove Clip Effects
  still removes it (`placer.clear`); parents, constraints and the camera stay. `show_in_front` on (a Solid-viewport aid,
  EEVEE renders ignore it). A mesh with depth-tested slots too: moved, `[front_layer_mixed_slots]`.
* `ensure` -- the scene structure, checked and repaired before anything moves: without it the moved objects are excluded
  from the main layers and composited nowhere. **The single-scene layout** of the shader `.blend` (no separate front
  scene or front camera): `WW_AlwaysFront` at the scene root, excluded in every view
  layer but `WW_Preview`; `WW_Preview` includes it and excludes every other root collection (a later `Effects` would
  otherwise draw twice) and has Use for Rendering **on** (a disabled layer is not rendered for the compositor: F12 then
  shows no front layer); the compositor effect group `WW_AlwaysFront` -- `RL Front` (`WW_Scene` / `WW_Preview`)
  Alpha Over the stack's image -- after the last compositor entry of the main image (the split stack's `WW_Rim` or `WW_HETACloth`,
  whichever is last; the one entry `WW_Compositor` of an older file) and before the entry `WW_Bloom`
  (found by entry name: its group is `Bloom` or `WW_GameBloom`). `WW_Scene` only;
  another scene, Blender before 5.3 or a stack without any of those entries / without the entry `WW_Bloom`:
  `[front_layer_not_installed]`, nothing moved. Update Scene Dependencies calls it where the collection exists. The
  compositor entries (`WW_Compositor`, `WW_HETACloth`, `WW_Rim`), `CompositorWuwa`, the `WW_Bloom` entry and
  `Cutscene Letterbox` are never touched.
"""

import bpy

from ..core import naming
from . import row_engine

RULE, CHAIN_RULE = "depth_test_off_front_layer", "front_class_from_chain"
DEPTH_FLAG, SEPARATE_FLAG = "bDisableDepthTest", "bEnableSeparateTranslucency"
DEPTH_PROPERTY, CLASS_PROPERTY, HOME = "ww_depth_test_off", "ww_front_class", "ww_home"
MAIN_SCENE = "WW_Scene"
FRONT_COLLECTION, PREVIEW_LAYER, GROUP = "WW_AlwaysFront", "WW_Preview", "WW_AlwaysFront"
CLASS_COLLECTION = {"A": FRONT_COLLECTION, "B": FRONT_COLLECTION}
# The entry the front layer follows: the last of these the stack has (split stack: WW_HETACloth, WW_Rim in this
# order; an older file: the one entry WW_Compositor).
ANCHORS = ("WW_Rim", "WW_HETACloth", "WW_Compositor")
BEFORE = "WW_Bloom"                                # an ENTRY name (its group is Bloom or WW_GameBloom); ANCHORS are group names
RL_NODE, OVER_NODE = "RL Front", "Front Over"
ITEMS = ("collection", "exclusions", "preview view layer", "effect group", "stack entry")


def handles(master):
    return row_engine.has_rule(master, RULE)


def separate_translucency(material_json):
    """Rule `front_class_from_chain`: `bEnableSeparateTranslucency` resolved leaf -> parents
    -> master. The first instance whose `BasePropertyOverrides` has `bOverride_EnableSeparateTranslucency` true decides
    (its value; an override without the value is false); none: the master's own value (None when absent)."""
    from ..core import json_read
    for path in [getattr(material_json, "path", None)] + list(getattr(material_json, "parents", []) or []):
        data = json_read.load(path) if path is not None else None
        entry = next((e for e in data if isinstance(e, dict) and isinstance(e.get("Properties"), dict)), None) \
            if isinstance(data, list) else None
        if entry is None:
            continue
        properties = entry["Properties"]
        if entry.get("Type") == "Material":
            return properties.get(SEPARATE_FLAG)
        block = properties.get("BasePropertyOverrides") or {}
        if block.get("bOverride_EnableSeparateTranslucency"):
            return bool(block.get(SEPARATE_FLAG, False))
    return None


def mark(ctx, material, info, where):
    """Fill time: the marker and the class from the master's flags. Returns True when marked."""
    from .masters import depth_mp
    if not handles(info.master) or not depth_mp.master_flag(info.json, DEPTH_FLAG):
        return False
    separate = separate_translucency(info.json) if row_engine.has_rule(info.master, CHAIN_RULE) \
        else depth_mp.master_flag(info.json, SEPARATE_FLAG)
    front_class = "B" if separate is False else "A"
    material[DEPTH_PROPERTY] = 1
    material[CLASS_PROPERTY] = front_class
    row_engine.code(ctx, "note", "depth_test_front_layer", "%s: depth test off in the game; its objects render on the "
                    "%s front layer (class %s)" % (where, CLASS_COLLECTION[front_class], front_class))
    if front_class == "B":
        row_engine.code(ctx, "warn", "front_layer_no_dof", "%s: drawn before DOF in the game, so DOF-blurred there; the "
                        "front layer has no DOF" % where)
    return True


def front_slots(obj):
    """(classes of the depth-test-off slots, whether a depth-tested slot is there too)."""
    classes, tested = [], False
    for slot in obj.material_slots:
        material = slot.material
        if material is not None and material.get(DEPTH_PROPERTY) == 1:
            classes.append(material.get(CLASS_PROPERTY) or "A")
        elif material is not None:
            tested = True
    return classes, tested


def route(ctx, scene):
    """After placement: every placed mesh of `scene` with a depth-test-off slot into its front collection. Returns the
    objects moved."""
    from . import placer
    from ..shading import black_hole
    wanted = []
    for obj in scene.objects:
        if obj.type != "MESH" or not obj.get(placer.PLACED) or black_hole.view_push_modifier(obj) is not None:
            continue                                            # a portal mesh is drawn through the star, never moved
        classes, tested = front_slots(obj)
        if not classes:
            continue
        target = CLASS_COLLECTION[sorted(classes)[0]]
        if any(naming.same(c.name, target) for c in obj.users_collection) and len(obj.users_collection) == 1:
            continue                                            # routed by an earlier run
        wanted.append((obj, target, tested))
    if not wanted:
        return []
    ok, why = ensure(scene, ctx.report)
    if not ok:
        row_engine.code(ctx, "warn", "front_layer_not_installed", "%s: %s, so %d depth-test-off object(s) stay on "
                        "the main layer (%s)" % (scene.name, why, len(wanted),
                                                 ", ".join(o.name for o, _t, _d in wanted)))
        return []
    moved = []
    for obj, target, tested in wanted:
        front = next(c for c in scene.collection.children if naming.same(c.name, target))
        homes = [c for c in obj.users_collection if c != front]
        if homes and not obj.get(HOME):
            obj[HOME] = homes[0].name
        if front not in obj.users_collection:
            front.objects.link(obj)
        for home in homes:
            home.objects.unlink(obj)
        obj.show_in_front = True
        if tested:
            row_engine.code(ctx, "warn", "front_layer_mixed_slots", "%s: depth-tested slots too; they skip the main "
                            "layer with it (split the object by material)" % obj.name)
        moved.append(obj)
    row_engine.code(ctx, "note", "front_layer_routed", "%s: %d object(s) moved to the front layer (%s); In Front set "
                    "on them is a Solid-viewport aid only" % (scene.name, len(moved), ", ".join(o.name for o in moved)))
    return moved


def installed(scene):
    return any(naming.same(c.name, name) for c in scene.collection.children for name in set(CLASS_COLLECTION.values()))


# ---------------------------------------------------------------------------------------- the scene structure

class Refused(Exception):
    pass


def layer_of(view_layer, collection):
    """The view layer's LayerCollection of `collection`, at any depth, or None."""
    todo = list(view_layer.layer_collection.children)
    while todo:
        found = todo.pop()
        if found.collection == collection:
            return found
        todo.extend(found.children)
    return None


def stack_names(scene):
    return [naming.strip_suffix(e.node_group.name) if e.node_group else None for e in scene.compositor_effects]


def entry_names(scene):
    """Entry names, same order and length as `stack_names` (both index `scene.compositor_effects`)."""
    return [naming.strip_suffix(e.name) for e in scene.compositor_effects]


def ensure_collection(scene):
    found = next((c for c in scene.collection.children if naming.same(c.name, FRONT_COLLECTION)), None)
    if found is not None:
        return found, "unchanged"
    found = bpy.data.collections.get(FRONT_COLLECTION) or bpy.data.collections.new(FRONT_COLLECTION)
    scene.collection.children.link(found)
    return found, "created"


def ensure_preview(scene, front):
    """`WW_Preview`: the front collection only, Use for Rendering on."""
    status = "unchanged"
    preview = scene.view_layers.get(PREVIEW_LAYER)
    if preview is None:
        preview = scene.view_layers.new(PREVIEW_LAYER)
        status = "created"
    if not preview.use:
        preview.use = True
        status = "repaired" if status == "unchanged" else status
    for layer in preview.layer_collection.children:
        want = layer.collection != front
        if layer.exclude != want:
            layer.exclude = want
            status = "repaired" if status == "unchanged" else status
    return preview, status


def ensure_exclusions(scene, front):
    status = "unchanged"
    for view_layer in scene.view_layers:
        layer = layer_of(view_layer, front)
        if layer is None:
            raise Refused("%s is not in view layer %s" % (front.name, view_layer.name))
        want = view_layer.name != PREVIEW_LAYER
        if layer.exclude != want:
            layer.exclude = want
            status = "repaired"
    return status


def group_ok(group, scene):
    nodes = {n.name: n for n in group.nodes}
    rl, over = nodes.get(RL_NODE), nodes.get(OVER_NODE)
    if rl is None or over is None or rl.bl_idname != "CompositorNodeRLayers" or over.bl_idname != "CompositorNodeAlphaOver":
        return False
    links = {(l.from_node.name, l.from_socket.name, l.to_node.name, l.to_socket.name) for l in group.links}
    return (rl.scene == scene and rl.layer == PREVIEW_LAYER and not over.inputs["Straight Alpha"].default_value
            and abs(over.inputs["Factor"].default_value - 1.0) < 1e-6 and group.allow_usage_in_scene_compositor_effect
            and {("Group Input", "Image", OVER_NODE, "Background"), (RL_NODE, "Image", OVER_NODE, "Foreground"),
                 (OVER_NODE, "Image", "Group Output", "Image")} <= links)


def ensure_group(scene):
    """The compositor effect group: `RL Front` (scene / WW_Preview) premultiplied Over the stack's image."""
    group = next((g for g in bpy.data.node_groups if naming.same(g.name, GROUP)
                  and g.bl_idname == "CompositorNodeTree"), None)
    status = "unchanged"
    if group is None:
        group = bpy.data.node_groups.new(GROUP, "CompositorNodeTree")
        status = "created"
    if group_ok(group, scene):
        return group, status
    status = "repaired" if status == "unchanged" else status
    group.nodes.clear()
    for item in list(group.interface.items_tree):
        group.interface.remove(item)
    group.interface.new_socket("Image", in_out="INPUT", socket_type="NodeSocketColor")
    group.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    made = {}
    for name, kind, location in (("Group Input", "NodeGroupInput", (-420, 60)), (RL_NODE, "CompositorNodeRLayers", (-420, -160)),
                                 (OVER_NODE, "CompositorNodeAlphaOver", (-100, 0)), ("Group Output", "NodeGroupOutput", (200, 0))):
        node = group.nodes.new(kind)
        node.name = node.label = name
        node.location = location
        made[name] = node
    made[RL_NODE].scene = scene
    made[RL_NODE].layer = PREVIEW_LAYER
    over = made[OVER_NODE]
    over.inputs["Factor"].default_value = 1.0
    over.inputs["Type"].default_value = "Over"
    over.inputs["Straight Alpha"].default_value = False
    group.links.new(made["Group Input"].outputs["Image"], over.inputs["Background"])
    group.links.new(made[RL_NODE].outputs["Image"], over.inputs["Foreground"])
    group.links.new(over.outputs["Image"], made["Group Output"].inputs["Image"])
    group.allow_usage_in_scene_compositor_effect = True
    group.use_fake_user = True
    return group, status


def anchor_index(names):
    """Index in `names` of the last anchor entry the stack has (ANCHORS), or None."""
    found = [names.index(a) for a in ANCHORS if a in names]
    return max(found) if found else None


def ensure_stack(scene, group):
    """One entry for the group, between the last anchor entry (`anchor_index`) and the entry `WW_Bloom` (found by entry name).
    Other entries may sit between them (for example Rim > AlwaysFront > Dithering > Bloom); an entry outside
    goes right after the anchor."""
    effects = scene.compositor_effects
    status = "unchanged"
    mine = [e for e in effects if e.node_group == group]
    for extra in mine[1:]:
        effects.remove(extra)
        status = "repaired"
    entry = mine[0] if mine else None
    if entry is None:
        entry = effects.new(name=GROUP)                 # appended at the end
        entry.node_group = group
        status = "created"
    if (entry.enable_for_render, entry.enable_for_preview) != (True, False):
        entry.enable_for_render, entry.enable_for_preview = True, False
        status = "repaired" if status == "unchanged" else status
    for _attempt in range(6):
        names = stack_names(scene)
        mine_at = next(i for i, e in enumerate(effects) if e.node_group == group)
        after = anchor_index(names)
        if after < mine_at < entry_names(scene).index(BEFORE):
            return status
        with bpy.context.temp_override(scene=scene):
            bpy.ops.scene.move_compositor_effect_to_index(name=entry.name,
                                                          index=after + 1 if mine_at > after else after)
        status = "repaired" if status == "unchanged" else status
    raise Refused("the stack could not be ordered (%s); reorder it in Compositor & Effects" % stack_names(scene))


def ensure(scene, report):
    """The front layer's scene structure, checked and repaired. Returns (ok, the reason it is not, or the per-item
    status line)."""
    if not naming.same(scene.name, MAIN_SCENE):
        return False, "not %s (the front layer is built there only)" % MAIN_SCENE
    names = stack_names(scene)
    missing = ([" / ".join(ANCHORS)] if anchor_index(names) is None else []) + ([BEFORE] if BEFORE not in entry_names(scene) else [])
    if missing:
        return False, "the compositor stack has no %s (%s)" % (" and no ".join(missing), " > ".join(map(str, names)))
    status = {}
    try:
        front, status["collection"] = ensure_collection(scene)
        _preview, status["preview view layer"] = ensure_preview(scene, front)
        status["exclusions"] = ensure_exclusions(scene, front)
        group, status["effect group"] = ensure_group(scene)
        status["stack entry"] = ensure_stack(scene, group)
    except Refused as refused:
        return False, str(refused)
    line = ", ".join("%s %s" % (item, status[item]) for item in ITEMS)
    report.note("effect: front layer of %s: %s; stack %s" % (scene.name, line, " > ".join(map(str, stack_names(scene)))))
    return True, line
