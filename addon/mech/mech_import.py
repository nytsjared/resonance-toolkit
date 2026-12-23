"""Import a mech: a root empty, then each part category's default part (and the fixed launchers) on objects of their
own, parented to the root, with the paint wired to the root's colour properties.

Every mesh runs the ordinary import stages with `ctx.slot_override`, which gives the empty slots the table's materials;
the mech materials are filled by the stages themselves. The root keeps what the panel needs: the mech id and, per
category, the part shown (`ww_mech_variant_<category>`).
"""

import bpy

from ..core import pipeline
from . import mech_dye, mech_effects, mech_rig, mech_slots, mech_table

ROOT_MARK = "ww_mech_root"
MECH_ID = "ww_mech_id"
VARIANT = "ww_mech_variant_"        # + category: the part id shown
PART_ID = "ww_mech_part_id"         # on a part's objects: the part id it belongs to ("fixed" for launchers)
ATTACH = "ww_mech_attach"           # on a part's top object: "<component>/<bone>"
FIXED = "fixed"
ROOT_NAME = "Mech"


def is_root(obj):
    return obj is not None and bool(obj.get(ROOT_MARK))


def category_objects(root, category):
    """Every object of one category under the root (all variants)."""
    return [o for o in root.children_recursive if o.get(mech_dye.PART_MARK) == category]


def make_root(scene, name=ROOT_NAME):
    root = bpy.data.objects.new(name, None)
    root.empty_display_type = "ARROWS"
    root[ROOT_MARK] = 1
    (scene.collection if scene is not None else bpy.context.scene.collection).objects.link(root)
    return root


def home(root, ctx):
    """The root in the mech's own collection, beside the parts the stages sorted there."""
    from ..importer import finish
    if getattr(ctx, "scene", None) is not None:
        finish.move(root, finish.main_collection(ctx))


def name_of(root):
    """The mech's name in the file: what its collections, part objects and rig are called."""
    from ..core import multi
    return multi.character_of(skeleton_of(root)) or root.name


def free_name(name):
    """`name`, or `name_2` and so on when a model of the file already has it."""
    from ..core import multi
    taken = {c.name for c in bpy.data.collections} | {o.name for o in bpy.data.objects if is_root(o)}
    for scene in bpy.data.scenes:
        taken |= multi.characters_in(scene)
    found, number = name, 2
    while found in taken:
        found, number = "%s_%d" % (name, number), number + 1
    return found


def set_colors(root, category, colors):
    for zone, value in zip(mech_dye.ZONES, colors):
        setattr(root, mech_dye.prop_name(category, zone), tuple(value))


def default_colors(export_root, part_row):
    return mech_table.default_colors(export_root, part_row)


def skeleton_of(root):
    """The armature the others hang on or follow: the one body armature directly under the root."""
    return next((o for o in root.children if mech_rig.is_leader(o)), None) or \
        next((o for o in root.children if o.type == "ARMATURE"), None)


def attach(piece, root, attach_row, report, skeleton=None):
    """Place `piece` (a part's top object) as the game does: a prop on its socket bone, in the game's own bone frame; a
    body part following the mech's skeleton bone for bone; the first body part on the root. True when on a bone."""
    from ..importer import attach as hang
    bone = attach_row.get("bone")
    piece[ATTACH] = "%s/%s" % (attach_row.get("component") or "", bone or "")
    if skeleton is None or piece is skeleton:
        piece.parent = root
        return False
    if not bone:
        if piece.type == "ARMATURE":
            hang.follow(skeleton, piece, piece.name, report)
        else:
            piece.parent = root
        return False
    # The socket's rest frame places the prop, so a mech that is already posed is put at rest meanwhile.
    before = skeleton.data.pose_position
    skeleton.data.pose_position = "REST"
    bpy.context.view_layer.update()
    try:
        return hang.on_bone(skeleton, piece, bone, None, piece.name, report)
    finally:
        skeleton.data.pose_position = before
        bpy.context.view_layer.update()


def import_mesh(ctx_maker, export_root, mesh_package, category, part_id, root, on_stage=None, skeleton=None):
    """One mesh through the stages. Returns (its top object, the part's objects), or (None, []) when the mesh is
    not in the export or imported nothing."""
    from ..importer import mesh_split
    path = mech_table.package_file(export_root, mesh_package, ".uemodel")
    if path is None:
        return None, []
    ctx = ctx_maker(path)
    ctx.whole_name = name_of(root)
    ctx.slot_override = mech_slots.slot_override(export_root, mesh_package)
    # The mech lays out its own parts: the blueprint's attachments and battle effects would come once per part.
    # Its effects are recorded once, on the leader (`mech_effects`).
    ctx.import_related = ctx.place_cues = False
    mech_effects.prepare_part(ctx, export_root, mech_table.mech(export_root, root.get(MECH_ID)), mesh_package)
    try:
        pipeline.run(ctx, verbose=False, on_stage=on_stage)
    finally:
        from ..importer import bp_overrides
        bp_overrides.force(ctx.model_path, None)
    home(root, ctx)
    top = getattr(ctx, "armature", None) or getattr(ctx, "mesh", None)
    objects = [o for o in mesh_split.objects(ctx) if o is not None]
    if top is None:
        return None, []
    members = [top] + [o for o in objects if o is not top]
    for obj in members:
        obj[mech_dye.PART_MARK] = category
        obj[PART_ID] = part_id
    attach(top, root, mech_slots.attach_of(export_root, mesh_package), ctx.report, skeleton)
    mech_effects.tag(top, members, mech_slots.attach_of(export_root, mesh_package))
    mech_dye.setup_part(root, category, [o for o in members if o.type == "MESH"])
    return top, members


def import_part(ctx_maker, export_root, root, category, part_row, on_stage=None):
    """Import every mesh of a part; returns [the objects made] (empty when no mesh is in the export)."""
    made = []
    skeleton = skeleton_of(root)
    for mesh in mech_slots.part_meshes(export_root, part_row):
        found = import_mesh(ctx_maker, export_root, mesh, category, part_row.get("id"), root, on_stage, skeleton)
        if found[0] is not None:
            made += found[1]
            skeleton = skeleton or next((o for o in found[1] if o.type == "ARMATURE"), None)
    return made


def set_visible(objects, shown):
    for obj in objects:
        obj.hide_set(not shown)
        obj.hide_viewport = not shown
        obj.hide_render = not shown


def import_mech(ctx_maker, root_export, mech_row, on_stage=None):
    """The mech's root object, with the default part of every category and the launchers imported. `ctx_maker(mesh
    path)` makes the import context; None when the mech has no default parts."""
    made = []
    try:
        return _import_parts(ctx_maker, root_export, mech_row, on_stage, made)
    except BaseException:
        # Leave no half-built mech behind: a lone empty looks like an import that never finished.
        for root in made:
            named = {name_of(root), name_of(root) + "_Main"}
            for obj in list(root.children_recursive) + [root]:
                bpy.data.objects.remove(obj)
            for collection in [c for c in bpy.data.collections if c.name in named and not c.all_objects]:
                bpy.data.collections.remove(collection)
        raise


def _import_parts(ctx_maker, root_export, mech_row, on_stage, made):
    """`import_mech`'s work; the root goes into `made` as soon as it exists."""
    mech_id = mech_row.get("id")
    root = None
    for category in mech_dye.PARTS:
        part_row = mech_table.default_part(root_export, category, mech_id)
        if part_row is None:
            continue
        if root is None:
            root = make_root(None, free_name(mech_table.label(mech_row) or ROOT_NAME))
            made.append(root)
            root[MECH_ID] = int(mech_id or 0)
        set_colors(root, category, default_colors(root_export, part_row))
        import_part(ctx_maker, root_export, root, category, part_row, on_stage)
        root[VARIANT + category] = int(part_row.get("id") or 0)
    if root is not None:
        import_launchers(ctx_maker, root_export, root, on_stage)
        if skeleton_of(root) is not None:
            mech_rig.mark(skeleton_of(root), root.name)
            bpy.context.view_layer.update()
            mech_rig.pose_carriers(skeleton_of(root))
            mech_effects.record(skeleton_of(root), root_export, mech_row)
    return root


def import_launchers(ctx_maker, export_root, root, on_stage=None):
    """The fixed forearm and shoulder launchers, painted with the torso."""
    from ..importer import attach as hang
    skeleton = skeleton_of(root)
    for mesh in mech_slots.launchers(export_root):
        top, _members = import_mesh(ctx_maker, export_root, mesh, "torso", FIXED, root, on_stage, skeleton)
        clip = mech_table.package_file(export_root, mech_slots.closed_clip(mesh), ".ueanim")
        if top is not None and top.type == "ARMATURE" and clip is not None:
            from ..core.report import Report
            hang.idle(top, clip, top.name, Report())


def set_variant(root, category, part_id, ctx_maker, export_root, on_stage=None):
    """Show one part of a category: imported on first use, the others hidden. Colours stay. Returns True when shown."""
    part_row = mech_table.part(export_root, part_id)
    if part_row is None:
        return False
    return mech_effects.around(skeleton_of(root), lambda: _set_variant(root, category, part_id, part_row, ctx_maker,
                                                                       export_root))


def _set_variant(root, category, part_id, part_row, ctx_maker, export_root):
    mine = [o for o in category_objects(root, category) if o.get(PART_ID) == part_id]
    if not mine:
        layer = bpy.context.view_layer
        active = layer.objects.active
        mine = import_part(ctx_maker, export_root, root, category, part_row)
        layer.objects.active = active           # the import leaves its own armature active
        if not mine:
            return False
        from ..core import modifiers
        modifiers.join_outlines(skeleton_of(root), [o for o in mine if o.type == "MESH"])
    others = [o for o in category_objects(root, category) if o.get(PART_ID) not in (part_id, FIXED)]
    set_visible(others, False)
    set_visible(mine, True)
    from ..rig import rig_generate, rig_remove, skeleton as rigs
    leader = skeleton_of(root)
    if mech_rig.is_leader(leader):
        mech_effects.collect(leader, export_root, mech_table.mech(export_root, root.get(MECH_ID)))
        mech_effects.carry_over(leader, mine)
    if mech_rig.is_leader(leader) and rig_generate.existing(rigs.character_of(leader)) is not None:
        rig_remove.show([o for o in mine if o.type == "ARMATURE"], hidden=True)     # the rig is what gets posed
    mech_dye.setup_part(root, category, [o for o in mine if o.type == "MESH"])
    root[VARIANT + category] = int(part_id)
    return True


def reset_part(root, category, export_root):
    """The category's four zones back to the shown part's default colours."""
    part_row = mech_table.part(export_root, root.get(VARIANT + category))
    set_colors(root, category, default_colors(export_root, part_row) or [mech_dye.WHITE] * 4)


def reset_all(root, export_root):
    for category in mech_dye.PARTS:
        reset_part(root, category, export_root)


def apply_preset(root, preset, export_root, ctx_maker=None, on_stage=None):
    """Put a preset's parts and colours on the mech. Returns (ok, message); a preset for another mech changes nothing."""
    if preset is None:
        return False, "no preset picked"
    if preset.get("mech") not in (None, root.get(MECH_ID)):
        other = mech_table.mech(export_root, preset.get("mech"))
        return False, "This preset is for %s" % (mech_table.label(other) or "another mech")
    for category, (part_id, colors) in mech_slots.preset_plan(export_root, preset).items():
        if part_id and part_id != root.get(VARIANT + category) and ctx_maker is not None:
            set_variant(root, category, part_id, ctx_maker, export_root, on_stage)
        set_colors(root, category, colors)
    root["ww_mech_preset"] = int(preset.get("id") or 0)
    return True, "Applied %s" % mech_table.label(preset)
