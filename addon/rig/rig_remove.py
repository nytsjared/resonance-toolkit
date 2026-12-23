"""Remove Rig -- back to the imported armature, as it was before Build Metarig.

Takes out the generated rig, its widgets and the metarig, and what Build Metarig and Generate
Rig left on the imported armature: the binding and chain-bind constraints that make it follow
the rig, the `WW Twist` and `WW Corrective` layers (all named in `GAME_CONSTRAINTS`), and the
bone collections Build Metarig sorted the skeleton into.

⚠ **The face panel goes with the rig.** Setup Face Panel merges a *copy* of the panel, and the
original stays loose in `FacePanel`. So Remove Rig deletes the copy's bones from the rig and
metarig, and the face-key drivers that read them; Setup Face Panel puts it back on whichever
armature is chosen next. Splitting the bones back out into a loose armature would leave a second
"original". A panel on the imported armature is left where it is.
"""

import bpy

from . import chain_rig, corrective, mecha_bind, metarig, rig_bind, rig_generate, skeleton, twist
from ..face import face_panel
from ..core import naming
from ..mech import mech_rig

# The constraint names Remove Rig takes off the imported armature: the binding layer (the mecha limbs' included),
# the twist and the corrective layers.
GAME_CONSTRAINTS = (rig_bind.CONSTRAINT_NAME, rig_bind.LOCATION_CONSTRAINT_NAME,
                    rig_bind.CHAIN_CONSTRAINT_NAME, *mecha_bind.NAMES, twist.CONSTRAINT_NAME,
                    corrective.CONSTRAINT_NAME)


# ----------------------------------------------------------------------- the face panel

def panel_bones(owner):
    """The face panel's bones on `owner`, or [] when it has none.

    The panel arrives with every bone in one bone collection of its own (`Bones`), and the
    join carries that collection over, so it is found through the marker bone rather than
    by name.
    """
    marker = owner.data.bones.get(face_panel.MARKER)
    if marker is None:
        return []
    for collection in marker.collections:
        if len(collection.bones) > 1:
            return [bone.name for bone in collection.bones]
    return [face_panel.MARKER]


def separate(owner, names):
    """Split `names` out of `owner` into a new armature. ⚠ No data path exists for it."""
    before = set(bpy.data.objects)
    wanted = set(names)
    with chain_rig.editable(owner):
        for obj in bpy.context.view_layer.objects:
            obj.select_set(False)
        owner.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        for bone in owner.data.edit_bones:
            chosen = bone.name in wanted
            bone.select = bone.select_head = bone.select_tail = chosen
        bpy.ops.armature.separate()
        bpy.ops.object.mode_set(mode="OBJECT")
    made = [o for o in bpy.data.objects if o not in before and o.type == "ARMATURE"]
    return made[0] if made else None


def clean_copy(panel, names):
    """What the separated armature took from the rig and does not want.

    `separate` copies the whole object: Rigify's `rig_id` -- which would put the rig's own
    UI on the panel -- and every Rigify driver, most of them on bones that stayed behind.
    """
    for holder in (panel, panel.data):
        for key in list(holder.keys()):
            del holder[key]
    for holder in (panel, panel.data):
        data = holder.animation_data
        if data is None:
            continue
        for curve in list(data.drivers):
            path = curve.data_path
            if 'bones["' in path and path.split('bones["', 1)[1].split('"', 1)[0] in names:
                continue
            data.drivers.remove(curve)
    panel.name = face_panel.PANEL
    panel.data.name = face_panel.PANEL


def retarget(old, new, names):
    """Point every shape-key driver that reads one of `names` on `old` at `new`."""
    wanted = set(names)
    moved = 0
    for key in bpy.data.shape_keys:
        data = key.animation_data
        if data is None:
            continue
        for curve in data.drivers:
            for variable in curve.driver.variables:
                for target in variable.targets:
                    if target.id is old and target.bone_target in wanted:
                        target.id = new
                        moved += 1
        if key.user is not None:
            key.user.update_tag()
    return moved


def home(panel):
    """Into the `FacePanel` collection when there is one, else the scene root."""
    target = naming.find(bpy.data.collections, face_panel.COLLECTION)
    if target is None or target not in bpy.context.scene.collection.children_recursive:
        target = bpy.context.scene.collection
    for collection in list(panel.users_collection):
        if collection != target:
            collection.objects.unlink(panel)
    if panel.name not in target.objects:
        target.objects.link(panel)


def rescue_panel(owner, report=None):
    """Separate the face panel's bones off `owner` into their own armature, put it in the `FacePanel` collection
    (or the scene root), and point the shape-key drivers that read those bones at it. Returns (panel, drivers
    moved). Nothing in the addon calls it; it is for scripts that keep the panel when the rig goes, where Remove
    Rig deletes it with `delete_panel`."""
    names = panel_bones(owner)
    if not names:
        return None, 0
    panel = separate(owner, names)
    if panel is None:
        return None, 0
    clean_copy(panel, names)
    home(panel)
    moved = retarget(owner, panel, names)
    if report is not None:
        report.note("the face panel (%d bones) was split off %s into %s, and %d driver "
                    "variable(s) now read it" % (len(names), owner.name, panel.name, moved))
    return panel, moved


def drop_drivers(owner, names):
    """Remove every shape-key driver with a variable reading one of `names` on `owner`."""
    wanted = set(names)
    removed = 0
    for key in bpy.data.shape_keys:
        data = key.animation_data
        if data is None:
            continue
        for curve in list(data.drivers):
            if any(target.id is owner and target.bone_target in wanted
                   for variable in curve.driver.variables for target in variable.targets):
                data.drivers.remove(curve)
                removed += 1
        if key.user is not None:
            key.user.update_tag()
    return removed


def delete_panel(owner, report=None):
    """Delete the merged panel copy from `owner`: its bones, and the drivers reading
    them. Returns (bones deleted, drivers removed). The loose original is not touched."""
    names = panel_bones(owner)
    if not names:
        return 0, 0
    drivers = drop_drivers(owner, names)
    wanted = set(names)
    with chain_rig.editable(owner):
        for obj in bpy.context.view_layer.objects:
            obj.select_set(False)
        owner.select_set(True)
        bpy.ops.object.mode_set(mode="EDIT")
        for bone in [b for b in owner.data.edit_bones if b.name in wanted]:
            owner.data.edit_bones.remove(bone)
        bpy.ops.object.mode_set(mode="OBJECT")
    if report is not None:
        report.note("the face panel copy (%d bones) was deleted from %s with %d face driver(s); "
                    "the original stays in %s" % (len(names), owner.name, drivers,
                                                  face_panel.COLLECTION))
    return len(names), drivers


# ------------------------------------------------------------------------ the armature

def strip(armature):
    """Take the rig step's constraints off the imported armature. Returns how many."""
    removed = 0
    for pose in armature.pose.bones:
        for constraint in list(pose.constraints):
            if naming.strip_suffix(constraint.name) in GAME_CONSTRAINTS:
                pose.constraints.remove(constraint)
                removed += 1
    return removed


def ungroup(armature):
    """Remove the bone collections Build Metarig made. Returns their names."""
    removed = []
    for collection in list(armature.data.collections_all):
        if naming.strip_suffix(collection.name) in skeleton.COLLECTIONS:
            removed.append(collection.name)
            armature.data.collections.remove(collection)
    return removed


def show(objects, hidden):
    """Hide or show `objects` on every view layer of the scene -- the eye, not the screen.

    The eye only stops the drawing. Disabling an object in the viewports instead could stop
    it being evaluated, and the imported armature still has to follow the rig and deform
    the mesh while it is out of sight.
    """
    for obj in objects:
        if obj is None:
            continue
        for view_layer in bpy.context.scene.view_layers:
            if obj.name in view_layer.objects:
                obj.hide_set(hidden, view_layer=view_layer)


def remove_object(obj):
    data = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    if data is not None and data.users == 0:
        bpy.data.armatures.remove(data)


def run(armature, character, report=None):
    """Remove Rig end to end. Returns (summary lines, problem)."""
    if armature is None:
        return [], "no imported armature to go back to"
    built = metarig.existing(character)
    rig = rig_generate.existing(character)
    if built is None and rig is None:
        return [], "%s has no metarig or rig to remove" % character

    lines = []
    for owner in (rig, built):
        if owner is None:
            continue
        bones, drivers = delete_panel(owner, report)
        if bones:
            lines.append("face panel copy deleted (%d bones, %d driver(s)); run Setup Face "
                         "Panel again to put one back" % (bones, drivers))

    if rig is not None:         # Build Face's drivers point at the rig: they go with it, so the face keys are free
        from ..face import face_build
        removed, _bones = face_build.clear(rig, armature, bones=False)
        if removed:
            lines.append("%d face driver(s) removed; run Build Face again to put them back" % removed)

    ui = getattr(built.data, "rigify_rig_ui", None) if built is not None else None
    discard_rig(character, built)
    if ui is not None and ui.users == 0:
        bpy.data.texts.remove(ui)
    if built is not None:
        remove_object(built)
        lines.append("rig, widgets and metarig removed")

    collection = naming.find(bpy.data.collections, character + metarig.RIG_COLLECTION_SUFFIX)
    if collection is not None and not collection.all_objects:
        bpy.data.collections.remove(collection)

    removed = strip(armature)
    groups = ungroup(armature)
    lines.append("%d constraint(s) and %d bone collection(s) taken off %s"
                 % (removed, len(groups), armature.name))

    # Hidden while the rig was there (it sits right under it); shown again.
    show([armature], hidden=False)
    if mech_rig.is_leader(armature):
        mech_rig.restore(armature)
    armature.update_tag()

    if report is not None:
        for line in lines:
            report.note("Remove Rig: " + line)
    return lines, ""


def discard_rig(character, built=None):
    """Take the existing rig and its widgets out, for Remove Rig.

    ⚠ **Clearing `rigify_target_rig` matters as much as removing the object.** Rigify
    remembers the rig it made on the metarig and generates *into* it next time; with a
    stale pointer the rebuild reuses the previous armature and every bone comes back a second
    time as `DEF-forearm.L.001`. That is silent -- the rig generates, it is just doubled.
    """
    if built is not None:
        built.data.rigify_target_rig = None
        built.data.rigify_widgets_collection = None
        built.data.rigify_rig_ui = None

    rig = rig_generate.existing(character)
    if rig is None:
        return False
    data = rig.data
    bpy.data.objects.remove(rig)
    if data.users == 0:
        bpy.data.armatures.remove(data)

    widgets = naming.find(bpy.data.collections,
                          rig_generate.WIDGET_PREFIX + character)
    if widgets is not None:
        for obj in list(widgets.objects):
            bpy.data.objects.remove(obj)
        bpy.data.collections.remove(widgets)
    return True
