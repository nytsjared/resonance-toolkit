"""A character BP's attached meshes and its state-effect cues, placed on the imported character, their
effect materials copied from the compendium's templates and filled.

The addon only reads exported files: `attachments.json` and `cues.json` at the export's top (the folder
holding `Client`, beside FModel's output), written by the extractor, and the packages they name.

* `effect_sources.prepare` (stage 5) -- read the two files when they belong to this character, walk every mesh,
  cue group, DataAsset and Niagara system they name, follow each material instance to its master,
  look the master up in `data/master_map.json`, and append the templates the plan needs.
* `add_objects` (stage 7, after the scene finishing and the black hole) -- import each mesh, place it on the
  imported armature (on a bone, bound to the body, or on its own armature), copy and fill the
  materials, hide what the game hides, name and collect it under `Effects`.
* A Niagara mesh renderer takes its scale, orientation, facing and sort from the system's
  `<NS>.niagara_transforms.json`, and its particle Color and DynamicMaterialParameters onto the
  copy's `NG_ES_Master`.

An attachment the import already has is skipped (Lupa's `Tail1` is inside
`R2T1LupaMd10011.uemodel`); the files are used only when `attachments.json`'s body sits in the
imported model's folder (each extraction overwrites them, and `cues.json` names no character);
everything reports under `effect`.
"""

import math
import re
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

from . import effect_fog, placeholder, row_engine
from ..importer import finish, model_import
from ..shading import heart
from ..core import json_read, multi, naming
from . import curve_tables, effect_materials, effect_sources, niagara_values, ue_space, user_params

EFFECTS = "Effects"                    # the scene's effects collection, `<BP>` and `<BP>_Cues` inside
CUES_SUFFIX = "_Cues"
KPOSE_SUFFIX = "_Kpose"         # the display-pose effects' collection
PIVOT_SUFFIX = "_Pivot"
ARMATURE_SUFFIX = "_Armature"
NO_BONE = (None, "", "None")
FACING_BASIS = (Matrix.Rotation(math.radians(-90.0), 4, "Z")
                @ Matrix.Rotation(math.radians(-90.0), 4, "Y"))
COPY_CAMERA = "WW Face Camera"
FACING_SUFFIX = "_Facing"
# An assumed step, not a game value: 0.01 mm toward the camera per sortOrderHint rank, the highest
# hint in front (EEVEE sorts by distance, UE by the hint). It only orders the layers: kept far below what shows,
# since it points along the placement camera's view and reads as an offset from any other angle (a weapon seen from
# the side, a system of 25 layers).
SORT_STEP = 0.00001

# The tags a toggle-state UI reads.
PROPS = ("ww_component", "ww_mesh", "ww_bone", "ww_visible_default", "ww_anim_class",
         "ww_cue", "ww_group")
PLACED = "ww_placer"                   # on everything this module made, collections included
COLLECTION_NAME = "ww_collection"       # on a placed collection: the name it was asked for (Blender may add `.001`)
ON_BODY_PROPERTY = "ww_on_body"         # the components whose cues the body carries (bound or skipped attachments)
CUE_PROPERTY = "ww_cue"                 # on every object a cue placed: its cue id


# ---------------------------------------------------------------------- stage 7

def suffix_of(ctx):
    """The suffix of this character's placed names: `_<n>` for a repeated character (`Lupa_2`), else empty."""
    found = multi.SUFFIX.match(ctx.character or "")
    return "_" + found.group("n") if found else ""


def child(parent, name):
    """The collection asked for as `name` under `parent`. Blender names are file-wide, so a second character's `Burst01`
    is made as `Burst01.001`: it is found by the name it was asked for (`COLLECTION_NAME`), then by its own name, then
    (a scene saved before the tag) by its name without Blender's `.001`."""
    children = list(parent.children)
    return (next((c for c in children if c.get(COLLECTION_NAME) == name), None)
            or next((c for c in children if c.name == name), None)
            or next((c for c in children if c.get(COLLECTION_NAME) is None and c.get(PLACED)
                     and naming.strip_suffix(c.name) == name), None))


def collection(parent, name, empty=True):
    """`name` under `parent`, made (and tagged) when missing; a re-run empties it first unless
    `empty` is False (a collection that holds other runs' collections)."""
    found = child(parent, name)
    if found is None:
        found = bpy.data.collections.new(name)
        found[PLACED] = True
        found[COLLECTION_NAME] = name
        parent.children.link(found)
    elif found.get(PLACED) and empty:
        clear(found)
    return found


def clear(target):
    """Remove what an earlier run placed here, objects and sub-collections, with the
    distortion-only objects placed for it, which live in `Distortion`."""
    from .masters import distortion_mp
    for child in list(target.children):
        clear(child)
        if child.get(PLACED):
            bpy.data.collections.remove(child)
    for obj in list(target.objects) + distortion_mp.placed_for(target):
        if obj.get(PLACED) and obj.name in bpy.data.objects:
            remove_placed(obj)


def remove_placed(obj):
    """An object this module made, with its own material copies and, for a sprite quad or a
    ribbon strip, its mesh data; its distortion twin first (it shares the mesh)."""
    from . import curve_tables, particle_spawn
    from .masters import refraction_mp
    if curve_tables.is_table(obj) and curve_tables.readers(obj):
        curve_tables.settle(obj)                # still read by another clip's objects: kept, in the neutral collection
        return
    read = curve_tables.tables_of(obj)          # its shared tables, dropped below once nothing reads them
    refraction_mp.remove_twin(obj)
    spawner = particle_spawn.forget(obj)        # its GN_ParticleSpawn anchor path goes with it
    owned = [s.material for s in obj.material_slots
             if s.material is not None and s.material.get("ww_own_material")]
    # Every placed mesh's data is ours too (imported, or a sprite quad / ribbon strip), and a placed light's.
    data = obj.data if obj.type in ("MESH", "LIGHT") else None
    receivers = obj.light_linking.receiver_collection if obj.type == "LIGHT" else None
    bpy.data.objects.remove(obj, do_unlink=True)
    # The mesh first: it holds the copy, which is only free once the mesh is gone.
    if data is not None and data.users == 0:
        (bpy.data.lights if isinstance(data, bpy.types.Light) else bpy.data.meshes).remove(data)
    if receivers is not None and receivers.users == 0 and not receivers.children:
        bpy.data.collections.remove(receivers)
    for material in owned:
        if material.users == 0:
            bpy.data.materials.remove(material)
    if spawner:
        particle_spawn.drop_quad()              # GN_ParticleSpawn's PS_UnitQuad, once unused
    curve_tables.drop_unread(read)


def effects_collection(scene):
    found = next((c for c in scene.collection.children if naming.same(c.name, EFFECTS)), None)
    if found is None:
        found = bpy.data.collections.new(EFFECTS)
        found[PLACED] = True
        scene.collection.children.link(found)
    # The `Distortion` view layer draws the scene's `Distortion` collection alone: the
    # colour effects stay out of it (their distortion twins live in that collection).
    from ..shading import distortion
    from ..importer import finish
    layer = scene.view_layers.get(distortion.LAYER)
    held = finish.layer_for(layer.layer_collection, found) if layer is not None else None
    if held is not None and not held.exclude:
        held.exclude = True
    return found


def particle_copy(ctx, step, path, target):
    """A mesh imported earlier in this run (a later particle of a list, or another step of the same mesh): a new
    object on a copy of the first import's mesh (its own datablock, so its own `ww_DynParam2`), not another import,
    which costs about 0.1 s each. None for the first, or anything but one static mesh."""
    cache = getattr(ctx, "particle_meshes", None)
    if cache is None:
        cache = ctx.particle_meshes = {}
    pristine = cache.get(str(path))
    try:
        data = pristine.copy() if pristine is not None else None
    except ReferenceError:
        data = None
    if data is None:
        return None
    obj = bpy.data.objects.new(data.name, data)
    obj[PLACED] = True
    target.objects.link(obj)
    return None, [obj]


def release_particle_meshes(ctx):
    """Remove the pristine particle meshes the copies were made from, once the run is placed: they have no
    user, and left in place they would be orphans in the file."""
    effect_materials.release_fill_cache(ctx)            # and the pristine filled material copies
    cache = getattr(ctx, "particle_meshes", None) or {}
    for key, data in list(cache.items()):
        try:
            if data.users == 0:
                held = [m for m in data.materials if m is not None]
                bpy.data.meshes.remove(data)
                for material in held:           # UEFormat's placeholder (WorldGridMaterial) it alone kept
                    if material.users == 0 and not material.use_fake_user:
                        bpy.data.materials.remove(material)
        except ReferenceError:
            pass
        del cache[key]


def import_mesh(ctx, path, target, blueprint=None):
    """The UEFormat import of `path`, moved into `target`; `blueprint` (package, component) is the blueprint component
    that draws it, whose material overrides it wears.
    Returns (armature or None, [meshes])."""
    new = model_import.import_model(ctx, ctx.scene, Path(path), blueprint)
    for obj in new:
        obj[PLACED] = True
        finish.move(obj, target)
    return (next((o for o in new if o.type == "ARMATURE"), None),
            [o for o in new if o.type == "MESH"])


def place_on(obj, carrier, bone, frame, local, update=True):
    """Parent to the carrier's bone (or the carrier) and put it at frame x local; the
    world matrix is set after parenting, so Blender's tail-based bone parent is taken care of.
    `bone` is a bone or its name: a `Bone` held across an import goes stale (an import switches
    modes, which rebuilds the bones), so the callers that import in between pass the name.
    `update` False: the caller has updated the view layer since the carrier last changed. The
    matrix_world setter reads only the carrier's matrix and pose, and a scene update per placed
    object costs more the fuller the scene is, which makes large effect sets slow."""
    obj.parent = carrier
    if bone is not None:
        obj.parent_type = "BONE"
        obj.parent_bone = bone if isinstance(bone, str) else bone.name
    else:
        obj.parent_type = "OBJECT"
    if update:
        bpy.context.view_layer.update()
    obj.matrix_world = socket_world(carrier, frame, local)


def socket_world(carrier, frame, local):
    """Where an attachment sits: the carrier's world, the bone's game frame (`ue_space.ue_bone_frame`, rest), then the
    attachment's own UE local transform."""
    return carrier.matrix_world @ frame @ local


COPY_SOCKET = "WW Socket Location"
ROOT_BONE = "Root"


def location_only(ctx, top, carrier, bone, local, name, home):
    """Place `top` at a socket's position in the carrier's orientation, as the game does (the burst
    wolf's copies have Lupa's rotation and `WeaponProp07`'s posed location, no socket rotation): a
    `_Pivot` empty on the carrier object follows the bone's head (the UE socket origin) by Copy
    Location, world to world; `top` hangs on it at `local`, in the carrier's orientation. Returns
    the pivot."""
    pivot = empty(ctx, name, home)
    pivot.parent = carrier
    pivot.parent_type = "OBJECT"
    pivot.matrix_parent_inverse = Matrix.Identity(4)
    pivot.matrix_basis = Matrix.Identity(4)
    constraint = pivot.constraints.new("COPY_LOCATION")
    constraint.name = COPY_SOCKET
    constraint.target = carrier
    constraint.subtarget = bone if isinstance(bone, str) else bone.name
    constraint.head_tail = 0.0
    constraint.owner_space = constraint.target_space = "WORLD"
    top.parent = pivot
    top.parent_type = "OBJECT"
    top.matrix_parent_inverse = Matrix.Identity(4)
    top.matrix_basis = local.copy()
    return pivot


def own_animation(ctx, armature, item, on):
    """Play a skeletal mesh DataAsset's `AnimationRef` on its placed armature, its first
    frame on `on` (the notify's on frame). Returns the action or None (reported)."""
    package = item.get("animation")
    if not package or armature is None:
        return None
    path = effect_sources.package_file(effect_sources.root_of(ctx), package, ".ueanim")
    if path is None or not path.is_file():
        ctx.report.note("effect: %s's animation %s is not in the export, so it stays in its rest "
                        "pose" % (armature.name, effect_sources.leaf(package)))
        return None
    from ..animation import anim_import
    action = anim_import.import_one(armature, path)
    if action is None:
        ctx.report.warn(effect_sources.CATEGORY, "%s: UEFormat imported nothing from %s" % (armature.name, path.name))
        return None
    start = float(action.frame_range[0])
    armature.animation_data.action = None
    track = armature.animation_data.nla_tracks.new()
    track.name = effect_sources.leaf(package)
    strip = track.strips.new(action.name, int(round(on)), action)
    strip.frame_start_ui = on
    strip.action_frame_start = start
    strip.extrapolation = "HOLD_FORWARD"
    action.use_fake_user = False
    ctx.report.note("effect: %s plays %s from frame %.2f" % (armature.name, effect_sources.leaf(package), on))
    return action


def blueprint_clips(root, anim_class):
    """(the `AnimSequence` packages an animation blueprint plays, its node kinds) -- from the ABP's JSON."""
    found, kinds = [], set()
    data = effect_sources.load_package(root, effect_sources.norm(anim_class)) if anim_class else None

    def walk(value):
        if isinstance(value, dict):
            name = str(value.get("ObjectName") or "")
            if name.startswith("AnimSequence'") and value.get("ObjectPath"):
                package = effect_sources.norm(value["ObjectPath"])
                if package not in found:
                    found.append(package)
            for key, item in value.items():
                if isinstance(key, str) and key.startswith("AnimGraphNode_"):
                    kinds.add(key)
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str) and "AnimGraphNode_" in value:
            kinds.update(re.findall(r"AnimGraphNode_[A-Za-z]+", value))
    walk(data or [])
    return found, kinds


def attachment_clip(ctx, armature, item, name):
    """A blueprint attachment whose animation blueprint plays one clip (Lupa's fires: `ABP_LupaFire_R` / `_L` ->
    `BaseAnim/Stand1`) is posed by it in game, not shown at rest: that clip, looped over the scene's frames, on its
    armature. Several clips (a weapon's combat set) or a missing one: noted, left at rest."""
    anim_class = item.get("animClass")
    if armature is None or not anim_class:
        return None
    root = effect_sources.root_of(ctx)
    clips, kinds = blueprint_clips(root, anim_class)
    if not clips:
        return None
    if len(clips) > 1:
        ctx.report.note("effect: %s: %s plays %d clips (chosen in game), so it stays at rest" % (
            name, effect_sources.leaf(effect_sources.norm(anim_class)), len(clips)))
        return None
    path = effect_sources.package_file(root, clips[0], ".ueanim")
    if path is None or not path.is_file():
        ctx.report.warn(effect_sources.CATEGORY, "%s: %s plays %s, which is not in the export, so it stays at rest" % (
            name, effect_sources.leaf(effect_sources.norm(anim_class)), effect_sources.leaf(clips[0])))
        return None
    from ..animation import anim_import
    action = anim_import.import_one(armature, path)
    if action is None:
        ctx.report.warn(effect_sources.CATEGORY, "%s: UEFormat imported nothing from %s" % (name, path.name))
        return None
    from ..animation import anim_import as clips_module
    if not clips_module.channels_of(action):
        # Lupa's left fire: `ELupaFireleftMd10011/BaseAnim/Stand1` names the right skeleton's bones (`Bone_Prop00N_R`),
        # its skeleton has `_L`; UE binds a clip by bone name too. Left at rest and reported.
        armature.animation_data.action = None
        bpy.data.actions.remove(action)
        ctx.report.warn(effect_sources.CATEGORY, "%s: %s names none of %s's bones, so it stays at rest" % (
            name, effect_sources.leaf(clips[0]), armature.name))
        return None
    scene = ctx.scene
    first, last = (float(v) for v in action.frame_range)
    armature.animation_data.action = None
    track = armature.animation_data.nla_tracks.new()
    track.name = effect_sources.leaf(clips[0])
    strip = track.strips.new(action.name, int(scene.frame_start), action)
    strip.action_frame_start, strip.action_frame_end = first, max(last, first + 1.0)
    span = scene.frame_end - scene.frame_start + 1
    strip.repeat = max(1.0, math.ceil(span / max(1.0, last - first)))
    action.use_fake_user = False
    extra = [k for k in sorted(kinds) if k.startswith("AnimGraphNode_") and k not in (
        "AnimGraphNode_Root", "AnimGraphNode_SequencePlayer", "AnimGraphNode_ComponentToLocalSpace",
        "AnimGraphNode_LocalToComponentSpace")]
    ctx.report.note("effect: %s plays %s from %s, looped%s" % (
        name, effect_sources.leaf(clips[0]), effect_sources.leaf(effect_sources.norm(anim_class)),
        "; not built: %s" % ", ".join(k[len("AnimGraphNode_"):] for k in extra) if extra else ""))
    return action


# On an object disabled only because its state is off.
STATE_DISABLED = "ww_state_disabled"


def hide(ctx, objects, disable=False):
    """Hide from the eye and the render. `disable`: also Disable in Viewports, which takes the object out of the
    scene's evaluation: a buff state's effects, hundreds of objects that would otherwise follow their bones and run
    their modifiers every frame while nobody sees them. A disabled object is evaluated again, at its bone, as soon as
    it is enabled (the State list does that when the state is picked)."""
    for obj in objects:
        obj.hide_render = True
        if disable and not obj.hide_viewport:
            obj.hide_viewport = True
            obj[STATE_DISABLED] = True          # enabled again by its state, unlike a helper disabled for good
        for layer in ctx.scene.view_layers:
            try:
                obj.hide_set(True, view_layer=layer)
            except RuntimeError:
                pass    # the object's collection is excluded from that layer


def tag(obj, **properties):
    for key, value in properties.items():
        obj["ww_" + key] = value if value is not None else ""


def place_attachment(ctx, item, home, carriers, suffix):
    """Place one BP component. Returns a report line."""
    body = ctx.armature
    base = "%s_%s" % (item["component"], effect_sources.leaf(item["mesh"]))
    name = base + suffix
    if item["duplicate"]:
        carriers[item["component"]] = body
        return "%s: skipped, the import already has it" % name
    path = effect_sources.package_file(effect_sources.root_of(ctx), item["mesh"], ".uemodel")
    if path is None or not path.is_file():
        ctx.report.warn(effect_sources.CATEGORY, "%s: %s.uemodel is not in the export, so it is not placed"
                                  % (name, effect_sources.leaf(item["mesh"])))
        return None
    if item.get("parent") not in (None,) + effect_sources.BODY_COMPONENTS:
        ctx.report.warn(effect_sources.CATEGORY, "%s: its parent component %s is not the body; placed on the "
                                  "body" % (name, item["parent"]))
    armature, meshes = import_mesh(ctx, path, home, (item.get("blueprint"), item["component"]))
    for mesh in meshes:
        mesh.name = name
    if armature is not None:
        armature.name = base + ARMATURE_SUFFIX + suffix
    local = ue_space.ue_local(item.get("location"), item.get("rotation"), item.get("scale"))

    if item.get("bone") not in NO_BONE:
        bone = ue_space.find_bone(body, item["bone"])
        frame = ue_space.ue_bone_frame(body, item["bone"])
        if bone is None or frame is None:
            for obj in meshes + ([armature] if armature else []):
                bpy.data.objects.remove(obj, do_unlink=True)
            ctx.report.warn(effect_sources.CATEGORY, "%s: the body has no bone %s, so it is not placed"
                                      % (name, item["bone"]))
            return None
        carrier = armature or (meshes[0] if meshes else None)
        if carrier is None:
            return "%s: the import brought no mesh" % name
        place_on(carrier, body, bone, frame, local)
        carriers[item["component"]] = carrier
        status = "on bone %s" % bone.name
        if attachment_clip(ctx, armature, item, name) is not None:      # its animation blueprint's one clip
            status += ", posed by its clip"
    else:
        groups = {g.name for m in meshes for g in m.vertex_groups}
        body_bones = {b.name for b in body.data.bones}
        if groups and groups <= body_bones:
            for mesh in meshes:
                world = mesh.matrix_world.copy()
                mesh.parent = body
                mesh.matrix_world = world
                for modifier in mesh.modifiers:
                    if modifier.type == "ARMATURE":
                        modifier.object = body
            if armature is not None:
                bpy.data.objects.remove(armature, do_unlink=True)
                armature = None
            carriers[item["component"]] = body
            status = "bound to the body armature"
        else:
            if armature is not None:
                place_on(armature, body, None, Matrix.Identity(4), local)
                carriers[item["component"]] = armature
            missing = sorted(groups - body_bones)
            ctx.report.warn(effect_sources.CATEGORY, "%s keeps its own armature at the body's origin: %d of "
                                      "its bones are not the body's (%s)"
                                      % (name, len(missing), ", ".join(missing[:8])))
            status = "own armature at the body's origin"

    for mesh in meshes:
        tag(mesh, component=item["component"], mesh=item["mesh"], bone=item.get("bone"),
            visible_default=bool(item.get("visible", True)), anim_class=item.get("animClass"))
    from . import related
    # A mesh with any non-effect slot is a model import (its effect slots get the model's effect copies):
    # the placer makes no copies for it. So is a component whose masters build model features (Calbrena's snake:
    # its `Effect_1`..`4` overlays and `OL_Snake` shell, the ForDragon rows' `extra_sections` / `outline_slot`).
    mis = [mi for _slot, mi in item["slots"]]
    if not related.mixed(ctx, mis) and not related.model_features(ctx, mis):
        for mesh in meshes:
            effect_materials.assign_materials(ctx, mesh, item["slots"])
    meshes = related.shade(ctx, path, armature, meshes, name, suffix)      # the related model's shading
    related.tag_placed(meshes + [armature], item["mesh"])
    related.drop_regular_copies(ctx, item["mesh"], keep=(ctx.armature,))
    if not item.get("visible", True):
        hide(ctx, meshes + ([armature] if armature is not None else []))
        status += ", hidden"
    return "%s: %s" % (name, status)


def empty(ctx, name, home):
    obj = bpy.data.objects.new(name, None)
    obj[PLACED] = True
    obj.empty_display_size = 0.05
    home.objects.link(obj)
    return obj


def face_camera(ctx, obj):
    """Turn `obj` with the scene camera: Copy Rotation, world to world, Replace, as
    `Daniya_ES_Pivot` does. It keeps its target if the user switches cameras later."""
    constraint = obj.constraints.new("COPY_ROTATION")
    constraint.name = COPY_CAMERA
    constraint.mix_mode = "REPLACE"
    constraint.owner_space = constraint.target_space = "WORLD"
    constraint.target = ctx.scene.camera
    if ctx.scene.camera is None:
        ctx.report.warn(effect_sources.CATEGORY, "%s: the scene has no camera, so it faces nothing" % obj.name)


def order_bucket(p):
    """A blended step's (priority, render queue, hint)."""
    layer = p["layer"]
    return (layer["priority"], layer["queue"] if layer["queue"] is not None else -1.0, layer["hint"])


def draw_order(planned):
    """The blended steps with a layering record, bottom first: (priority, render queue, hint, the system's plan
    order, its rank in the file). `sort_offsets` stacks them along the view axis; the draw-order combiner joins
    them in it."""
    blended = [p for p in planned if p.get("layer") and p["layer"]["blended"]]
    systems = []
    for p in planned:
        if p.get("system") not in systems:
            systems.append(p.get("system"))
    return sorted(blended, key=lambda p: order_bucket(p) + (systems.index(p.get("system")), p["layer"]["rank"]))


def sort_offsets(planned, ctx=None, where=""):
    """{id(step): offset} along the view axis, 0 for the renderer drawn last and
    one `SORT_STEP` further back per earlier one. With the extractor's layering files:
    every blended renderer (sprites and ribbons too; Masked / Opaque get none), ordered by
    (`translucencySortPriority`, render queue, `SortOrderHint`, the system's plan order, its
    rank in the file); ties within a system and between systems are reported (index / plan
    order kept). Steps without a layering record: the camera-facing meshes, one step
    back per rank below the highest hint, ties sharing a depth."""
    offsets = {}
    old = [p for p in planned if not p.get("layer") and p["particle"] and not p.get("kind")
           and p["particle"].get("facing") in niagara_values.CAMERA_FACING]
    hints = sorted({p["particle"]["sort"] for p in old}, reverse=True)
    offsets.update({id(p): -SORT_STEP * hints.index(p["particle"]["sort"]) for p in old})
    ordered = draw_order(planned)
    if not ordered:
        return offsets
    last = len(ordered) - 1
    for i, p in enumerate(ordered):
        offsets[id(p)] = -SORT_STEP * (last - i)
    if ctx is not None:
        groups = {}
        for p in ordered:
            groups.setdefault(order_bucket(p), []).append(p)
        for key, members in groups.items():
            if len(members) < 2:
                continue
            names = ", ".join("%s %s" % (effect_sources.leaf(p.get("system") or ""), p["layer"]["id"])
                              for p in members)
            spread = len({p.get("system") for p in members}) > 1
            row_engine.code(ctx, "note", "sort_tie_systems" if spread else "sort_tie",
                            "%s: priority %s, render queue %s, hint %s shared by %s; %s order kept"
                            % (where, key[0], key[1], key[2], names,
                               "plan" if spread else "the file's index"))
    return offsets


LAYERING_SUFFIX = ".niagara_layering.json"
OPAQUE_BLENDS = ("BLEND_Opaque", "BLEND_Masked")


def load_layering(root, system):
    """The extractor's `<NS>.niagara_layering.json`, or None."""
    path = effect_sources.package_file(root, system, LAYERING_SUFFIX) if system else None
    if path is None or not path.is_file():
        return None
    data = json_read.load(path)
    return data if isinstance(data, dict) and data.get("format") == "wuwa.niagara_layering" \
        else None


def layer_of(ctx, layering, entry, export):
    """One renderer's ordering data from the layering file, or None."""
    if layering is None or export is None:
        return None
    record = next((r for r in layering.get("renderers") or [] if r.get("export") == export), None)
    if record is None:
        return None
    rank = next((o.get("rank") for o in layering.get("order") or []
                 if o.get("id") == record.get("id")), None)
    spawned = layering.get("spawnedBy") or []
    by_asset = next((s for s in spawned if effect_sources.leaf(s.get("dataAsset") or "") == entry.get("name")),
                    None)
    priority = (by_asset or (spawned[0] if len(spawned) == 1 else {})).get(
        "translucencySortPriority", 0)
    blends = [((m.get("blendMode") or {}).get("value")) for m in record.get("materials") or []]
    reads = any((m.get("bEffectSpaceRead") or {}).get("value") for m in record.get("materials") or [])
    if reads and ctx is not None:
        row_engine.code(ctx, "note", "effect_space_read", "%s %s reads the effect space "
                        "(bEffectSpaceRead): a buff's objects are drawn only through the marked faces of the star; a "
                        "clip's are drawn as they are"
                        % (effect_sources.leaf(layering.get("system") or ""), record.get("id")))
    return {"id": record.get("id"), "priority": priority or 0, "queue": record.get("renderQueue"),
            "hint": record.get("sortOrderHint") or 0,
            "rank": rank if rank is not None else 10 ** 6, "sort_mode": record.get("sortMode"),
            "blended": any(b and b not in OPAQUE_BLENDS for b in blends), "read": reads}


def camera_offset(ctx, parent, location, offset):
    """`offset` (metres, negative = away) along the direction from `location` (in
    `parent`'s space) to the scene camera at placement, as a translation in that space. `parent`
    is a pivot `place_on` put down: its matrix_world was set, so no scene update is needed."""
    camera = ctx.scene.camera if ctx.scene is not None else None
    if not offset or camera is None:
        return Matrix.Identity(4)
    towards = parent.matrix_world.inverted() @ camera.matrix_world.translation - Vector(location)
    if towards.length < 1e-9:
        return Matrix.Identity(4)
    return Matrix.Translation(towards.normalized() * offset)


def renderer_line(ctx, label, item, plan, inputs, written):
    """One report note per Niagara renderer, sprites and ribbons included."""
    if plan.get("kind"):
        from . import sprites
        ctx.report.note("effect: %s renderer %s (%s %s): %s" % (
            label, item["export"], plan["kind"], effect_sources.leaf(plan.get("material") or ""),
            "; ".join(sprites.describe(plan))))
        return
    parts = ["not placed, %s" % plan["reason"]] if not plan["placed"] else \
        ["scale %s" % (niagara_values.rounded(plan["scale"]),)]
    parts.extend(plan["notes"])
    if inputs is not None:
        _found, runtime, used, series, _ages = inputs
        if written:
            from . import effect_keys
            parts.append("particle inputs %s" % ", ".join(written))
            if series:
                parts.append("%d over age: %s" % (
                    len(series), "keyed" if plan.get("keyed_materials")
                    else "set at %s" % effect_keys.label(plan.get("material_age")
                                                         or effect_keys.SPAWN)))
        parts.extend(runtime)
        if used:
            parts.append("using %s" % ", ".join(used))
    elif plan["record"] is not None:
        parts.append("version-1 transforms file, no particle inputs")
    ctx.report.note("effect: %s renderer %s (%s): %s"
                    % (label, item["export"], effect_sources.leaf(item["mesh"]), "; ".join(parts)))


def plan_steps(ctx, entries, local, notes, ages=False, lasting=False):
    """Every mesh a group's DataAssets would place: [{item, anchor, particle,
    inputs, system, delay}]. `local` is the cue's (or notify's) transform; `ages`: a notify's
    renderers are planned over the particle's age, for keying."""
    root = effect_sources.root_of(ctx)
    planned = []
    for entry in entries:
        notes.extend(entry["notes"])
        transforms = None
        if entry["system"]:
            transforms, note = niagara_values.load_transforms(
                root, entry["system"], entry["name"] if entry.get("user") or entry.get("user_other") else None)
            if note:
                notes.append(note)
            niagara_values.assumed_values(ctx, transforms, entry["system"])
        transforms, rewrites, sibling = user_overrides(ctx, entry, transforms)
        layering = load_layering(root, entry["system"])
        # The cue's (or notify's) transform x the group's own transform x the DataAsset's.
        group = entry.get("group") or {}
        group_local = ue_space.euler_local(group.get("location"), group.get("rotation"),
                                  group.get("scale"))
        anchor = local @ group_local @ ue_space.euler_local(
            *(None if entry.get(k) == effect_sources.CURVE else entry.get(k)
              for k in ("location", "rotation", "scale")))
        # The DataAsset's own lifetime from its own start (the group's delay): `notifies.window`.
        own_times = {"asset_life": entry.get("life"), "asset_delay": entry.get("delay") or 0.0}
        from .masters import decal
        for found in entry.get("decals") or ():
            # The decal box composes as UE's FTransform (decal.box_of), from these two.
            planned.append({"item": decal.item(found), "anchor": anchor, "particle": None,
                            "inputs": None, "system": None, "delay": entry.get("delay") or 0.0,
                            "layer": None, "decal": found, "frames": (local, group_local),
                            "group_package": entry.get("source"), "group_key": id(group)})
        for item in entry["items"]:
            # One step per particle of a version-5 `particles` list, else the one particle.
            views = niagara_values.particle_views(transforms, item["export"], ages) if item["export"] is not None else None
            steps = []
            for index, (particle, view) in enumerate(views or [(None, transforms)]):
                plan = (niagara_values.particle_plan(item, view, entry["system"], ages, getattr(ctx, "material_age", None))
                        if item["export"] is not None else None)
                if plan is not None and particle is not None:
                    niagara_values.mark_particle(plan, particle, index, len(views))
                if plan is not None and particle is None and ages and index == 0:
                    emitter_curves(ctx, plan, entry["system"], item["export"])
                inputs = (niagara_values.particle_inputs(plan["record"], getattr(ctx, "material_age", None))
                          if plan and plan["record"] else None)
                if index == 0:
                    niagara_values.bound_params(ctx, entry, item, plan.get("record") if plan else None)
                mis = item["materials"] or [mi for _slot, mi in effect_sources.mesh_slots(root, item["mesh"]) if mi]
                # Masters that cannot draw this renderer mark it for the placeholder or refuse it; once it is
                # refused, the rest are not asked.
                from . import masters as hooks
                for master in hooks.modules(hooks.REFUSE_MESH):
                    if plan is not None and plan["placed"]:
                        master.refuse(ctx, plan, mis)
                steps.append({"item": item, "anchor": anchor, "particle": plan, "inputs": inputs,
                              "system": entry["system"],
                              "delay": (entry.get("delay") or 0.0) + niagara_values.spawn_time(particle, plan),
                              "particle_index": index if particle is not None else None,
                              "particle_uid": particle.get("uniqueId") if particle is not None else None,
                              "particle_spawn": niagara_values.spawn_time(particle, plan),
                              "layer": layer_of(ctx, layering, entry, item["export"]),
                              "user_rows": user_params.table_rows(rewrites, item["export"]),
                              "user_asset": sibling, **own_times})
            if views:
                list_cut(ctx, transforms, item["export"], entry["system"])
            from . import particle_spawn
            planned.extend(particle_spawn.choose(ctx, steps, entry["system"], item, ages, transforms, lasting))
        particles = entry.get("particles") or []
        if particles and not effect_sources.place_sprites(ctx):
            kinds = sorted({p["kind"] for p in particles})
            notes.append("%s: %d %s renderer(s) not placed (the sprites option is off)"
                         % (entry["name"], len(particles), " / ".join(kinds)))
            continue
        from . import sprites
        for item in particles:
            # Sprites per particle too; a ribbon joins its emitter's particles, so it stays one strip.
            views = niagara_values.particle_views(transforms, item["export"], ages) if item["kind"] == sprites.SPRITE else None
            steps = []
            for index, (particle, view) in enumerate(views or [(None, transforms)]):
                plan = sprites.plan(item, view, entry["system"])
                if particle is not None:
                    niagara_values.mark_particle(plan, particle, index, len(views))
                if index == 0:
                    niagara_values.bound_params(ctx, entry, item, plan.get("record"))
                skip = effect_sources.skipped(ctx.placer.materials.get(plan["material"]))                     if plan["placed"] and plan.get("material") else None
                if skip:
                    plan.update(placed=False, reason=skip)          # a utility pass: nothing to draw
                if plan["placed"]:
                    why = sprites.ready(ctx, plan)
                    unbuilt = placeholder.unbuilt(ctx.placer.materials.get(plan["material"])) \
                        if why and plan.get("material") else None
                    if unbuilt:
                        placeholder.mark(plan, unbuilt)             # placed with the flat placeholder
                    elif why:
                        plan.update(placed=False, reason=why)
                if plan["placed"]:
                    from .masters import ray_s
                    ray_s.refuse(ctx, plan, [plan.get("material")])
                if plan["placed"] and not plan.get(placeholder.KEY):
                    from .masters import m_effect
                    m_effect.refuse(ctx, plan, [plan.get("material")])
                steps.append({"item": item, "anchor": anchor, "particle": plan, "inputs": None,
                              "system": entry["system"],
                              "delay": (entry.get("delay") or 0.0) + niagara_values.spawn_time(particle, plan),
                              "particle_index": index if particle is not None else None,
                              "particle_uid": particle.get("uniqueId") if particle is not None else None,
                              "particle_spawn": niagara_values.spawn_time(particle, plan),
                              "kind": item["kind"],
                              "layer": layer_of(ctx, layering, entry, item["export"]),
                              "user_rows": user_params.table_rows(rewrites, item["export"]),
                              "user_asset": sibling, **own_times})
            if views:
                list_cut(ctx, transforms, item["export"], entry["system"])
            from .masters import m_effect
            from . import particle_spawn
            chosen = particle_spawn.choose(ctx, steps, entry["system"], item, ages, transforms, lasting)
            m_effect.sprite_source(ctx, chosen, entry["system"])
            planned.extend(chosen)
    return planned


def user_overrides(ctx, entry, transforms):
    """(transforms, rewrites, the DataAsset's name when its sibling files are read, else None) for the DataAsset's
    User.* overrides. The extractor's `<NS>.<DA>.niagara_*` files already hold them (`userParameters`): read
    as they are, never rewritten again. Without them, the interim `user_params` rewrite. Reported once per DataAsset
    and run."""
    params, other = entry.get("user") or {}, entry.get("user_other") or []
    if not entry.get("system") or not (params or other):
        return transforms, {}, None
    seen = getattr(ctx, "user_params_seen", None)
    if seen is None:
        seen = ctx.user_params_seen = set()
    key = (entry.get("name"), entry.get("system"))
    first = key not in seen
    seen.add(key)
    where = "%s (%s)" % (entry.get("name"), effect_sources.leaf(entry["system"]))
    block = (transforms or {}).get("userParameters")
    if isinstance(block, dict):
        if first:
            sibling_report(ctx, where, block)
        return transforms, {}, entry["name"]
    transforms, rewrites, unresolved, values = user_params.apply(transforms, params)
    if not first:
        return transforms, rewrites, None
    row_engine.code(ctx, "note", "niagara_user_param", "%s: no %s.%s.niagara_* files from the extractor, so the "
                    "placer's interim rewrite" % (where, effect_sources.leaf(entry["system"]), entry.get("name")))
    defaults = (transforms or {}).get("userDefaults") or {}
    for name, param in sorted(params.items()):
        line = "%s: %s; system default %s" % (where, user_params.describe(name, param), defaults.get(name, "none"))
        if user_params.varies(param):
            line += "; it changes over PassTime, held at the effect's start"
        row_engine.code(ctx, "note", "niagara_user_param", line)
    for export, done in sorted(rewrites.items(), key=lambda kv: str(kv[0])):
        for attribute, comps in sorted(done.items()):
            letters = "".join(user_params.channels({}, attribute)[c][-1] for c in sorted(comps))
            row_engine.code(ctx, "note", "niagara_user_param", "%s renderer %s: %s.%s rewritten from %s (%s)" % (
                where, export, attribute, letters, ", ".join(sorted({v[2] for v in comps.values()})),
                ", ".join("k %s" % round(v[1], 5) for _c, v in sorted(comps.items()))))
    for export, left in sorted(unresolved.items(), key=lambda kv: str(kv[0])):
        row_engine.code(ctx, "warn", "niagara_user_param_default", "%s renderer %s: %s; the extractor's values use "
                        "the system default there" % (where, export, "; ".join(
                            "%s = %g reaches %s" % (n, values.get(n, 0.0), ", ".join(sorted(set(k))))
                            for n, k in sorted(left.items()))))
    if other:
        row_engine.code(ctx, "warn", "niagara_user_param_default", "%s: %s not applied (colour / vector User.* "
                        "overrides)" % (where, ", ".join(other)))
    if not transforms and params:
        row_engine.code(ctx, "warn", "niagara_user_param_default", "%s: no transforms file, so its parameters are "
                        "not applied" % where)
    return transforms, rewrites, None


def sibling_report(ctx, where, block):
    """The extractor's `userParameters` of a DataAsset sibling file: one note per parameter, a warning for one the
    system does not expose (`applied` false: the game's Set*Parameter does nothing)."""
    for row in block.get("parameters") or []:
        name = row.get("name") or row.get("key")
        line = "%s: %s = %s (%s, from the extractor's DataAsset files, PassTime %s)" % (
            where, name, niagara_values.rounded(row.get("value")) if isinstance(row.get("value"), list)
            else row.get("value"), row.get("source"), block.get("passTime"))
        if row.get("applied") is False:
            row_engine.code(ctx, "warn", "niagara_user_param_default", line + "; not applied in game: %s"
                            % (row.get("reason") or "not exposed by the system"))
            continue
        if row.get("source") == "curve":
            line += "; a curve, held at that PassTime"
        row_engine.code(ctx, "note", "niagara_user_param", line)


def emitter_curves(ctx, plan, system, export):
    """Report a mesh renderer built from the representative particle whose material inputs read the emitter's age
    (`atAge.atEmitterAge`): the representative is evaluated at emitter age 0, and a mesh copy has no factor to
    multiply the curve in (sprites and ribbons do)."""
    record = plan.get("record") or {}
    holders = [record, record.get("materialInputs") or {}, record.get("attributes") or {}]
    names = sorted({k for h in holders if isinstance(h, dict) for k, v in h.items() if isinstance(v, dict)
                    and isinstance(v.get("atAge"), dict) and v["atAge"].get("atEmitterAge")})
    if names:
        row_engine.code(ctx, "warn", "mesh_emitter_curve", "%s renderer %s: %s read(s) the emitter's age; the mesh "
                        "copy shows the value at emitter age 0" % (effect_sources.leaf(system), export,
                                                                   ", ".join(names)))


def list_cut(ctx, transforms, export, system):
    """Report a version-5 particle list cut at the extractor's cap (`count.truncated`): the emitter spawns more than
    the copies placed. Once per renderer and run."""
    emitter = next((e for e in (transforms or {}).get("emitters") or []
                    if any(r.get("export") == export for key in niagara_values.RENDERER_LISTS
                           for r in e.get(key) or [])), None)
    count = ((emitter or {}).get("particles") or {}).get("count") if isinstance((emitter or {}).get("particles"),
                                                                                  dict) else None
    if not isinstance(count, dict) or not count.get("truncated"):
        return
    seen = getattr(ctx, "list_cut_seen", None)
    if seen is None:
        seen = ctx.list_cut_seen = set()
    if (system, export) in seen:
        return
    seen.add((system, export))
    row_engine.code(ctx, "warn", "particles_truncated", "%s renderer %s (%s): the particle list stops at the "
                    "extractor's cap of %s; the emitter spawns more, so later particles are not placed"
                    % (effect_sources.leaf(system), export, emitter.get("name"), count.get("cap")))


def mesh_pivot(ctx, item, name):
    """The renderer's `PivotOffset` as a shift of the mesh in its own space, in Blender metres, or None when it is
    zero. The game moves the mesh by it before the particle's scale and rotation, so a flipped or scaled particle
    swings the mesh about the moved point (a renderer that leaves it out would draw the mesh far from its place).
    An offset set in another space than the mesh's is reported and left out."""
    pivot = ue_space.ue_vector(item.get("pivot"))
    if pivot is None or pivot.length < 1e-9:
        return None
    space = item.get("pivot_space") or "Mesh"
    if space != "Mesh":
        row_engine.code(ctx, "warn", "pivot_space_unsupported", "%s: PivotOffset %s is in %s space, so it is left out"
                        % (name, tuple(item["pivot"]), space))
        return None
    return pivot


def key_basis(obj, matrix, frame):
    """Key an object's local transform on `frame`."""
    obj.rotation_mode = "QUATERNION"
    obj.location, obj.rotation_quaternion, obj.scale = matrix.decompose()
    for path in ("location", "rotation_quaternion", "scale"):
        obj.keyframe_insert(path, frame=frame)


def build_step(ctx, step, carrier, bone, frame, target, stem, suffix, offset=0.0, keyed=None):
    """One planned mesh: import it, place it, give it its materials.
    Returns (attached, meshes, made) -- `attached` hangs on the carrier -- or None when its
    .uemodel is missing. `keyed(age) -> frame`: the transforms over age are keyed on those frames."""
    item, plan, inputs = step["item"], step["particle"], step["inputs"]
    if step.get("decal") is not None:
        from .masters import decal
        return decal.build(ctx, step, carrier, bone, frame, target, stem, suffix)
    if step.get("buff"):
        from . import particle_spawn                    # a buff's stream: one looping spawner
        return particle_spawn.build_cue(ctx, step, carrier, bone, frame, target, stem, suffix)
    if step.get("kind"):
        from . import sprites
        return sprites.build(ctx, step, carrier, bone, frame, target, stem, suffix, keyed,
                             offset)
    root = effect_sources.root_of(ctx)
    path = effect_sources.package_file(root, item["mesh"], ".uemodel")
    if path is None or not path.is_file():
        return None
    armature, meshes = particle_copy(ctx, step, path, target) or import_mesh(ctx, path, target)
    top = armature or (meshes[0] if meshes else None)
    if top is None:
        return None
    if armature is None and len(meshes) == 1 and str(path) not in ctx.particle_meshes:
        ctx.particle_meshes[str(path)] = meshes[0].data.copy()      # the pristine mesh for later uses
    name = "%s_%s" % (stem, effect_sources.leaf(item["mesh"]))
    if step.get("particle_index") is not None:
        name += "_P%02d" % step["particle_index"]                   # one object per particle
    for mesh in meshes:
        mesh.name = name + suffix
        if armature is not None and mesh.parent is None:
            mesh.parent = armature
    if armature is not None:
        armature.name = name + ARMATURE_SUFFIX + suffix
    made = meshes + ([armature] if armature else [])
    curves = None                   # a particle renderer's curve group, below
    table = None                    # or its curve table
    if plan is None and step.get("location_only") and bone is not None:
        # A notify's mesh DataAsset: at the socket's position, in the body's orientation.
        attached = location_only(ctx, top, carrier, bone, step["anchor"],
                                 name + PIVOT_SUFFIX + suffix, target)
        made.append(attached)
    elif plan is None:
        # A skeletal or static mesh DataAsset: no particle, placed at its anchor.
        place_on(top, carrier, bone, frame, step["anchor"], update=False)   # updated by the caller
        attached = top
    else:
        # `_Pivot` at the bone (cue x DataAsset local); a camera-facing renderer also
        # gets `_Facing` at the particle's position, turned with the camera.
        attached = empty(ctx, name + PIVOT_SUFFIX + suffix, target)
        place_on(attached, carrier, bone, frame, step["anchor"], update=False)
        made.append(attached)
        top.parent = attached
        top.matrix_parent_inverse = Matrix.Identity(4)
        facing = None
        from .masters import batch_mp, m_effect, pbr_effect, sky_effect
        batch = batch_mp.geometry_facing(ctx, step)                 # GN_ES_BatchBillboard turns each element
        geometry_facing = batch or pbr_effect.geometry_facing(ctx, item) \
            or sky_effect.geometry_facing(ctx, item, plan) \
            or m_effect.geometry_facing(ctx, step)                    # GN_ES_MeshFacing turns it
        if plan["facing"] in niagara_values.CAMERA_FACING and not geometry_facing:
            facing = empty(ctx, name + FACING_SUFFIX + suffix, target)
            facing.parent = attached
            face_camera(ctx, facing)
            made.append(facing)
            top.parent = facing
        keys = plan["keys"] if plan["keys"] and keyed is not None else \
            [(None, plan["location"], plan["rotation"], plan["scale"])]
        if plan.get("surface_spawn"):
            # A skinned-mesh spawn: a point of the character's body, the same at every age.
            point = surface_point(ctx, carrier, attached, step, name)
            if point is not None:
                plan["location"] = point
                keys = [(age, point, rotation, size) for age, _location, rotation, size in keys]
        from .masters import base_ref, foliage_vat, mesh_wpo, refraction_mp
        mis = [mi for mi in (item["materials"] or [m for _s, m in effect_sources.mesh_slots(root, item["mesh"])]) if mi]
        masters = {getattr(ctx.placer.materials.get(mi), "master", None) for mi in mis}
        # GN_FoliageWind bends a tuft about the object's origin and GN_ES_ParticleScale scales about it: with the table
        # moving the vertices to the particle position first, a far tuft bends by its distance from the effect origin
        # and its position shrinks by its scale (Lili's grass would be drawn as a ball). As for a WPO mesh,
        # the object carries the particle's position and rotation; the table
        # group only scales.
        frame_on_object = any(mesh_wpo.wants(ctx.placer.materials.get(mi)) for mi in mis) \
            or any(foliage_vat.handles(m) for m in masters)
        # A curve group scales the vertices itself: the object keeps scale 1. A hand-made curve-group entry wins
        # over the renderer's curve table; the table group carries what it reads, the object the rest. A mesh whose
        # stack ends in GN_ES_MeshWPO keeps its particle rotation and position on the object: the table group would
        # turn the vertices but not the tangent frame the vertex stage reads.
        table = curve_tables.plan(ctx, step, geometry_facing, facing is not None,
                                  frame_on_object=frame_on_object)
        curves = base_ref.entry_for(ctx, step, meshes[0] if meshes else None, name, table is not None)
        if curves and curve_tables.migrated(curves):
            # A migrated entry: the entry stays for the object placement (no `object_keys`), the table group
            # carries the entry's constants; no tables file: reported, no curve group.
            curves, table = curve_tables.migrated_choice(ctx, step, curves, table, name)
        elif table is not None and curves:
            curve_tables.no_table(ctx, step, name, "the hand-made curve set %s wins over the curve table"
                                  % (curves.get("curve_set") or curves["group"]))
            table = None
        elif table is not None:
            keys = curve_tables.object_keys(table, keys)        # the table object is made when a modifier reads it
        elif not curves:
            curve_tables.no_table(ctx, step, name, "no curve table for this renderer: %s" % (
                "the transforms file's values over age" if plan.get("keys") else "the constant path"))
        if batch:
            keys = batch_mp.object_keys(ctx, step, table, keys)     # the emitter frame only (the batch group scales)
        from .masters import vat_tools
        held = vat_tools.object_scale(step, curves)
        # The renderer's pivot shift goes first, under the particle's scale and rotation: on the object here; the
        # curve-table group applies it itself, and a hand-made curve set or a geometry-facing group carries its own.
        pivot = mesh_pivot(ctx, item, name) if not (curves or geometry_facing) else None
        shift = Matrix.Translation(pivot) if pivot is not None and table is None else Matrix.Identity(4)
        keyed_at = []           # (frame, matrix) of each transform key, for the camera offset below
        for age, location, rotation, scale in keys:
            size = Matrix.Identity(4) if curves else Matrix.Diagonal(scale).to_4x4()
            if held is not None:
                size = held                 # a particle's initial scale stays in the object matrix
            size = size @ shift
            if geometry_facing:
                rotation = Matrix.Identity(4)       # orientation, pivot and camera offset are in the geometry
            if facing is not None:
                facing.matrix_basis = Matrix.Translation(location)
                top.matrix_basis = (Matrix.Translation((0.0, 0.0, offset))
                                    @ FACING_BASIS @ rotation @ size)
            else:
                # The view-axis stack along the direction to the camera at placement.
                top.matrix_basis = (camera_offset(ctx, attached, location, offset)
                                    @ Matrix.Translation(location) @ rotation @ size)
            if age is not None:
                at = keyed(age)
                key_basis(top, top.matrix_basis.copy(), at)
                keyed_at.append((at, top.matrix_basis.copy()))
                if facing is not None:
                    facing.keyframe_insert("location", frame=at)
        if curves and curves.get("camera_offset"):
            # The renderer's CameraOffset, baked toward the scene camera (not keyed).
            from .masters import vertex_anim
            moved = vertex_anim.camera_offset(ctx, top, attached, curves["camera_offset"], name + suffix)
            if moved is not None:
                for at, matrix in keyed_at:         # into the keys too, or playback drops it
                    key_basis(top, Matrix.Translation(moved) @ matrix, at)
        if refraction_mp.bakes(ctx, masters):
            # The particle scale baked into the vertices, the normals kept.
            refraction_mp.bake_scale(ctx, top, len(keys) > 1, top.name)
    particle = inputs[0] if inputs else None
    series = inputs[3] if inputs else None
    label = "%s_%s" % (effect_sources.leaf(step["system"]), item["export"]) if step["system"] else None
    from . import effect_keys
    if plan is not None:
        plan["material_age"] = effect_keys.choice(ctx)
        plan["keyed_materials"] = bool(series) and keyed is not None and \
            effect_keys.animate(ctx)
    from . import related
    # A DataAsset model with any non-effect slot is a model import (related.shade): its
    # effect slots get the model's effect copies, and the placer makes none.
    model_import = plan is None and related.mixed(ctx, item["materials"] or [
        m for _s, m in effect_sources.mesh_slots(root, item["mesh"])])
    if plan is None:
        related.tag_placed(meshes, item["mesh"])        # the mesh package, read by a fill (cloud_card bounds)
    if step.get("particle_index") is not None and armature is None and len(meshes) == 1:
        from . import particle_merge                    # joined with its renderer's other particles at the end
        particle_merge.remember(ctx, meshes[0], "%s|%s" % (name[:name.rfind("_P")] + suffix, label),
                                step["particle_index"])
    for mesh in meshes:
        if label:
            mesh["ww_renderer"] = label     # `<NS>_<export>`: which renderer drew it
        if plan is not None and plan.get(placeholder.KEY):
            placeholder.apply(mesh, plan[placeholder.KEY])      # an undecoded permutation, drawn flat
            continue
        if model_import:
            continue
        effect_materials.assign_materials(ctx, mesh, effect_sources.mesh_slots(root, item["mesh"]), item["materials"],
                         particle, label, series, keyed, inputs[4] if inputs else None,
                         niagara_values.unbound_of(plan["record"]) if plan and plan.get("record") else None,
                         niagara_values.bound_values(plan["record"])[0] if plan and plan.get("record")
                         else None, curves=curves["group"] if curves else
                         curve_tables.GROUP if table is not None else None,
                         spawn_delay=step.get("particle_spawn") or 0.0)
        if curves and curve_tables.migrated(curves):
            curve_tables.apply_entry(ctx, mesh, table, curves, step, keyed, mesh.name)
        elif curves:
            from .masters import base_ref
            base_ref.apply_group(ctx, mesh, curves, plan, keyed, mesh.name, step)
        elif table is not None:
            curve_tables.apply(ctx, mesh, table, step, keyed, mesh.name)
        if plan is not None:
            from . import masters as hooks
            for master in hooks.modules(hooks.APPLY_BUILT):
                master.apply(ctx, mesh, step, mesh.name)
        if plan is not None:
            from .masters import subuv
            subuv.apply(ctx, mesh, plan, mesh.name)                                 # ww_DynParam2
            from .masters import ray_s
            for slot in mesh.material_slots:                                        # a bound DP2
                if slot.material is not None:
                    ray_s.dp2(ctx, slot.material, mesh, plan, slot.material.get("ww_master"), mesh.name)
    if plan is None:
        # A skeletal / static mesh DataAsset (a prop, a weapon): its own model's shading.
        shaded = related.shade(ctx, path, armature, meshes, name + suffix, suffix)
        made += [o for o in shaded if o not in made]
        meshes = shaded
        related.tag_placed(meshes + [armature], item["mesh"])
        related.drop_regular_copies(ctx, item["mesh"], keep=(ctx.armature, carrier))
    from .masters import distortion_mp, refraction_mp
    for mesh in meshes:
        twin = refraction_mp.twin(ctx, mesh)            # its distortion twin
        if twin is not None:
            made.append(twin)
        distortion_mp.relocate(ctx, mesh, target)       # to `Distortion` alone if it is distortion-only
        vertex_stage(ctx, mesh, plan, path, keyed, step.get("particle_spawn") or 0.0)    # GN_ES_MeshWPO
        if plan is not None:
            from . import masters as hooks
            for master in hooks.modules(hooks.APPLY_LAST):
                master.apply(ctx, mesh, step, mesh.name)     # modifiers that end the stack
        if table is not None:
            curve_tables.finish(ctx, mesh, table, mesh.name)
    return attached, meshes, made


def surface_point(ctx, carrier, attached, step, where):
    """A skinned-mesh spawn's position in `attached`'s space: a point of the carrier's body meshes in their imported
    pose. The game draws a random triangle per particle; particle i of n takes the centroid of the triangle at
    (i + 0.5) / n of the body's total area (a deterministic stand-in, reported). None without a body."""
    import numpy as np
    bodies = [o for o in getattr(carrier, "children_recursive", ()) if o.type == "MESH" and not o.get(PLACED)
              and any(m.type == "ARMATURE" and m.object == carrier for m in o.modifiers)]
    centres, areas = [], []
    for body in bodies:
        mesh = body.data
        mesh.calc_loop_triangles()
        count = len(mesh.loop_triangles)
        if not count:
            continue
        co = np.empty(len(mesh.vertices) * 3, dtype=np.float64)
        mesh.vertices.foreach_get("co", co)
        world = np.array(body.matrix_world, dtype=np.float64)
        co = co.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]
        tris = np.empty(count * 3, dtype=np.int64)
        mesh.loop_triangles.foreach_get("vertices", tris)
        a, b, c = (co[tris.reshape(-1, 3)[:, k]] for k in range(3))
        centres.append((a + b + c) / 3.0)
        areas.append(0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1))
    if not centres:
        row_engine.code(ctx, "warn", "surface_spawn_no_body", "%s: spawned on the character's skinned mesh, but %s "
                        "has no body mesh; placed at the socket" % (where, getattr(carrier, "name", carrier)))
        return None
    centres, areas = np.concatenate(centres), np.concatenate(areas)
    plan = step.get("particle") or {}
    index, count = step.get("particle_index") or 0, plan.get("particle_count") or 1
    cumulative = np.cumsum(areas)
    pick = min(int(np.searchsorted(cumulative, (index + 0.5) / count * cumulative[-1])), len(centres) - 1)
    bpy.context.view_layer.update()
    local = attached.matrix_world.inverted() @ Vector(centres[pick])
    row_engine.code(ctx, "note", "surface_spawn_assumed", "%s: a skinned-mesh spawn at the centroid of body triangle "
                    "%d of %d (particle %d of %d, area-stratified; the game draws a random triangle), %s m from the "
                    "socket; its motion after spawn is not evaluated" % (
                        where, pick, len(centres), index + 1, count, round(local.length, 3)))
    return local


def vertex_stage(ctx, mesh, plan, path, keyed=None, spawn_delay=0.0):
    """`GN_ES_MeshWPO` on a mesh whose MI (any slot) asks for it."""
    from .masters import mesh_wpo
    for slot in mesh.material_slots:
        mi = slot.material.get(effect_materials.MI_PROPERTY) if slot.material is not None else None
        info = ctx.placer.materials.get(mi) if mi else None
        if info is None:
            info = next((i for i in ctx.placer.materials.values()
                         if getattr(i, "name", None) == mi), None)
        if mesh_wpo.wants(info):
            from .masters import vat_tools
            return mesh_wpo.apply(ctx, mesh, info, plan.get("record") if plan else None, path,
                                  vat_tools.wpo_system_age(ctx, info, keyed, spawn_delay))
    return None


def place_cue(ctx, cue, home, carriers, suffix):
    """One gameplay cue's meshes, hidden. Returns a report line. A Kpose entry
    (a display-pose effect) brings its own `local` (a quaternion transform) and stays shown: the display pose's
    effects are permanent."""
    kpose = cue.get("id") == "Kpose"
    label = "%s %s (%s)" % ("kpose" if kpose else "cue", cue["id"] if not kpose else cue.get("bone"),
                            effect_sources.leaf(cue["group"]) or "no group")
    if cue["skip"]:
        return "%s: skipped, %s" % (label, cue["skip"])
    carrier = carriers.get(cue.get("component"))
    if carrier is None:
        return "%s: skipped, component %s is not placed" % (label, cue.get("component"))
    bone_name = cue.get("bone") if cue.get("bone") not in NO_BONE else None
    bone = ue_space.find_bone(carrier, bone_name) if bone_name else None
    frame = ue_space.ue_bone_frame(carrier, bone_name) if bone_name else Matrix.Identity(4)
    if bone_name and (bone is None or frame is None):
        return "%s: skipped, %s has no bone %s" % (label, carrier.name, bone_name)
    bone = bone.name if bone is not None else None    # the imports below rebuild bones
    bpy.context.view_layer.update()     # the carrier's matrix and pose, once: build_step does not update per object
    # A Kpose entry and a clip effect bring their own local transform.
    cue_local = cue["local"] if "local" in cue else ue_space.euler_local(cue.get("location"), cue.get("rotation"),
                                                                cue.get("scale"))

    notes = []
    planned = plan_steps(ctx, cue["entries"], cue_local, notes, lasting=bool(cue.get("at_import")))
    cue_scene_time(ctx, planned, label)
    offsets = sort_offsets([p for p in planned if not p["particle"] or p["particle"]["placed"]],
                           ctx, label)
    from . import combiner
    # A system that needs one object in game order: its joined renderers get no draw-order step.
    joins = combiner.plan(ctx, [p for p in planned if not p["particle"] or p["particle"]["placed"]], label)
    joined = {id(s) for steps in joins.values() for s in steps}
    meshes_by_step = {}
    target, made, placed = None, [], 0
    portals = []                # the objects of renderers whose materials read the effect space
    for step in planned:
        item, plan, inputs = step["item"], step["particle"], step["inputs"]
        if plan is not None and not plan["placed"]:
            renderer_line(ctx, label, item, plan, inputs, [])
            continue
        if target is None:
            target = collection(home, "%s_%s%s%s" % (cue["id"] if not kpose else bone_name,
                                                     effect_sources.leaf(cue["group"]), cue.get("part") or "", suffix))
        built = build_step(ctx, step, carrier, bone, frame, target,
                           str(cue["id"]) if not kpose else "Kpose", suffix,
                           0.0 if id(step) in joined else offsets.get(id(step), 0.0))
        if built is None:
            notes.append("%s.uemodel is not in the export" % effect_sources.leaf(item["mesh"]))
            continue
        attached, meshes, objects = built
        if kpose and not cue.get("attach", True) and attached is not None:
            # Not attached: placed once at the socket, then left there in world space.
            world = attached.matrix_world.copy()
            attached.parent = None
            attached.matrix_world = world
        for mesh in meshes:
            tag(mesh, component=cue.get("component"), mesh=item["mesh"], bone=bone_name,
                visible_default=kpose, anim_class=None, cue=str(cue["id"]), group=cue["group"])
        if plan is not None:
            renderer_line(ctx, label, item, plan, inputs,
                          sorted(inputs[0]) if inputs and inputs[0] else [])
        made.extend(objects)
        meshes_by_step[id(step)] = meshes
        if (step.get("layer") or {}).get("read"):
            portals.extend(step.get("portal_objects") or objects)
        placed += len(meshes)
        clip_armature = next((o for o in objects if o.type == "ARMATURE"), None)
        for sub in cue.get("clip_effects") or ():
            if clip_armature is not None and sub["mesh"] == item["mesh"]:
                # The clip's effects on the armature that plays it (Changli's mask flame).
                notes.append("clip effect " + place_cue(ctx, sub, home, dict(carriers, **{
                    effect_sources.NOTIFY_CARRIER: clip_armature}), suffix))
    notes.extend(cue.get("clip_notes") or ())
    owner = getattr(ctx, "armature", None)
    for entry in cue["entries"]:
        if entry.get("light"):
            row_engine.code(ctx, "note", "effect_light_cue", "%s: point light %s not built (a gameplay cue has no "
                            "timeline for its lifetime clock)" % (label, entry["light"]["name"]))
        if entry.get("fog") and owner is not None:
            # The group's effect fog: off until the State list shows the cue (a Kpose's is permanent).
            if effect_fog.register(ctx, effect_fog.CUE, effect_fog.cue_key(owner.name, cue["id"] if not kpose
                                                                           else "Kpose"),
                                   owner.name, entry["fog"], active=kpose) is not None:
                notes.append("effect fog %s" % entry["fog"]["name"])
    from .masters import sky_effect
    sky_effect.check_camera(ctx, made, label)                       # reports clip_end_below_sky
    for system, steps in joins.items():
        # The joined renderers into hidden sources, one combiner object rendering them in game order.
        combined, sources = combiner.build(ctx, cue["id"] if not kpose else "Kpose", system, steps, meshes_by_step,
                                           target, suffix, label)
        if combined is not None:
            made = [o for o in made if o not in sources] + [combined]
            for mesh in sources:
                if CUE_PROPERTY in mesh:
                    del mesh[CUE_PROPERTY]                  # the State list shows the combiner, never a source
    if portals and target is not None:
        from ..shading import black_hole
        notes.append(black_hole.make_portals(ctx, portals))
    if not kpose:
        for obj in made:
            obj[CUE_PROPERTY] = str(cue["id"])         # every object, pivots and twins too
        hide(ctx, made, disable=True)
    if portals:
        from . import particle_spawn
        for obj in portals:
            particle_spawn.sync_clock(obj, ctx.scene)       # a hidden stream keeps no clock
    if kpose and cue.get("tag") not in (None, "", "None"):
        notes.append("skeletal tag %s not used" % cue["tag"])
    tail = ("; " + "; ".join(sorted(set(notes)))) if notes else ""
    if not placed:
        if target is not None and not target.objects:
            bpy.data.collections.remove(target)
        return "%s: nothing to place (%s)%s" % (
            label, "no mesh renderers" if not planned else "no renderer placeable", tail)
    return "%s: %d mesh(es) on %s%s, %s%s" % (
        label, placed, carrier.name, (" / " + bone) if bone else "", "shown" if kpose else "hidden",
        tail)


def cue_scene_time(ctx, planned, label):
    """With Animate effect materials on, a cue's mesh renderers whose curve group ages with the scene (a curve table)
    play once from the scene's first frame: `spawn_frame` = first frame + the particle's spawn delay. Off, a cue has
    no timeline and shows the Effect material age."""
    from . import effect_keys
    if not effect_keys.animate(ctx):
        return
    scene = ctx.scene
    fps = scene.render.fps / (scene.render.fps_base or 1.0)
    timed = 0
    for step in planned:
        plan = step.get("particle")
        if plan is None or not plan.get("placed") or step.get("decal") is not None or step.get("kind"):
            continue
        step["spawn_frame"] = scene.frame_start + float(step.get("delay") or 0.0) * fps
        timed += 1
    if timed:
        row_engine.code(ctx, "note", "cue_scene_time", "%s: %d mesh renderer(s) age with the scene from frame %d "
                        "(Animate effect materials; the cue plays once)" % (label, timed, scene.frame_start))


def cue_collection_name(cue, suffix):
    """The collection `place_cue` puts a cue's objects in."""
    return "%s_%s%s" % (cue["id"], effect_sources.leaf(effect_sources.norm(cue.get("group") or "")), suffix)


def carriers_of(armature):
    """{component: carrier} after the import: the body's components, and each placed attachment's armature
    (its mesh when it has none, the body when it was bound to it), found by the `ww_component` tag."""
    carriers = {component: armature for component in effect_sources.BODY_COMPONENTS + tuple(armature.get(ON_BODY_PROPERTY) or ())}
    for obj in armature.children_recursive:
        component = obj.get("ww_component")
        if obj.type != "MESH" or not component or obj.get("ww_cue") or component in carriers:
            continue
        if obj.get("ww_mech_part_id") and obj.hide_render:
            continue                                # a mech's other sword: the shown one carries the effects
        parent = obj.parent
        if parent is not None and parent.type == "ARMATURE" and parent != armature:
            carriers[component] = parent
        elif any(m.type == "ARMATURE" and m.object == armature for m in obj.modifiers):
            carriers[component] = armature          # bound to the body
        else:
            carriers[component] = obj               # a static mesh on a bone
    return carriers


@json_read.cached
def place_cues_later(armature, cue_ids, shader_blend=None, compendium_blend=None):
    """The State list's first pick of a buff: its cues placed now, as the import would
    have placed them (hidden), in the character's `<BP>_Cues` collection. A cue already there is not placed
    again. Returns ([the cues' collections], [report lines])."""
    from ..animation import notifies
    from ..core import prefs
    path, root = effect_sources.cues_file(armature), effect_sources.placer_root(armature)
    data = json_read.load(path) if path else None
    weapon_home = None
    if path is None:
        # A weapon has no cues file: its clip states' table (`weapon_cues`), placed on its own armature.
        from . import weapon_cues
        from ..states import controller_states
        data = weapon_cues.for_armature(armature)
        root = root or controller_states.export_root(armature)[0]
        weapon_home = weapon_cues.home_name(armature) if data else None
    if not isinstance(data, dict):
        return [], ["the cues file %s is not readable%s" % (path or armature.get(effect_sources.CUES_FILE_PROPERTY)
                                                            or "(none recorded at import)", "" if path else
                                                            "; if the export moved, choose its folder again in the add-on's Preferences")]
    ctx = notifies.context_for(armature, Path(root), shader_blend or prefs.shader_blend(),
                               compendium_blend or prefs.compendium_blend())
    ctx.placer.blueprint = armature.get(effect_sources.BLUEPRINT_PROPERTY) or ""
    suffix = suffix_of(ctx)
    effects = effects_collection(ctx.scene)
    home = collection(effects, weapon_home or armature.get(effect_sources.CUE_HOME_PROPERTY)
                      or ctx.placer.blueprint + CUES_SUFFIX + suffix, empty=False)
    from ..importer import finish
    finish.paint(home, finish.colour_of(armature))
    wanted = {int(i) for i in cue_ids}
    found, todo = [], []

    def remember(package):
        if package and package not in ctx.placer.materials:
            ctx.placer.materials[package] = effect_sources.material_info(Path(root), package, ctx.report)

    for cue in data.get("cues") or []:
        try:
            if int(cue.get("id")) not in wanted:
                continue
        except (TypeError, ValueError):
            continue
        group = effect_sources.norm(cue.get("group") or "")
        played = dict(cue, group=effect_sources.swap(ctx, Path(root), group) if group else group)   # a skin's swap
        done = child(home, cue_collection_name(played, suffix))
        if done is not None:
            found.append(done)
        else:
            todo.append(effect_sources.cue_entry(ctx, Path(root), cue, remember))
    for name in sorted({i.template for i in ctx.placer.materials.values() if i.template}):
        ctx.placer.templates[name] = heart.append_material(
            ctx, name, effect_sources.CATEGORY, "the placed meshes that need it keep their imported materials")
    carriers = carriers_of(armature)
    pose = armature.data.pose_position
    if todo:
        armature.data.pose_position = "REST"    # sockets are read in the rest pose
        bpy.context.view_layer.update()
    try:
        for entry in todo:
            line = place_cue(ctx, entry, home, carriers, suffix)
            if line:
                ctx.report.note("effect: " + line)
            made = child(home, cue_collection_name(entry, suffix))
            if made is not None:
                found.append(made)
    finally:
        if todo:
            armature.data.pose_position = pose
            bpy.context.view_layer.update()
    if todo:
        from ..shading import distortion
        from .masters import distortion_mp, refraction_mp
        from . import front_layer
        front_layer.route(ctx, ctx.scene)
        if any(o.get(refraction_mp.TWIN_OF) for o in ctx.scene.objects) or distortion_mp.present(ctx.scene):
            distortion.scene_state(ctx.scene, ctx.report)
        bpy.context.view_layer.objects.active = armature
    from . import particle_merge
    particle_merge.run(ctx)                                             # one object per renderer's particles
    release_particle_meshes(ctx)
    effect_fog.follow(ctx.scene)                                        # the Effect Fog checkbox
    from ..shading import shader_assets
    shader_assets.complete(ctx)                                         # appended groups' images from the export
    lines = ["[%s] %s" % (category, message) for category, message in ctx.report.warnings]
    return found, lines + list(ctx.report.notes)


def add_objects(ctx):
    """Stage 7: place the attachments, cues and display-pose effects. Returns the objects placed."""
    plan = getattr(ctx, "placer", None)
    if plan is None:
        return []
    if ctx.armature is None:
        ctx.report.warn(effect_sources.CATEGORY, "no imported armature, so nothing from %s is placed"
                                  % plan.blueprint)
        return []
    before = {o.as_pointer() for o in bpy.data.objects if o.get(PLACED)}     # by identity: re-placed objects reuse names
    suffix = suffix_of(ctx)
    if not plan.cues and not getattr(plan, "kpose", ()) and all(i["duplicate"] for i in plan.attachments):
        # Nothing to place now (the option off, the cues left to the State list): no collections.
        ctx.armature[effect_sources.CUE_HOME_PROPERTY] = plan.blueprint + CUES_SUFFIX + suffix
        ctx.armature[ON_BODY_PROPERTY] = sorted(i["component"] for i in plan.attachments)
        for item in plan.attachments:
            ctx.report.note("effect: %s_%s%s: skipped, the import already has it"
                            % (item["component"], effect_sources.leaf(item["mesh"]), suffix))
        from ..states import buff_states
        buff_states.register_list(ctx, plan.buff_states)
        ctx.placer_objects = []
        return []
    effects = effects_collection(ctx.scene)
    home = collection(effects, plan.blueprint + suffix)
    carriers = {component: ctx.armature for component in effect_sources.BODY_COMPONENTS}
    lines = [place_attachment(ctx, item, home, carriers, suffix) for item in plan.attachments]
    cue_home = None
    for cue in plan.cues:
        if cue_home is None:
            cue_home = collection(effects, plan.blueprint + CUES_SUFFIX + suffix)
        lines.append(place_cue(ctx, cue, cue_home, carriers, suffix))
    if cue_home is not None and not cue_home.children and not cue_home.objects:
        bpy.data.collections.remove(cue_home)
        cue_home = None
    ctx.armature[effect_sources.CUE_HOME_PROPERTY] = plan.blueprint + CUES_SUFFIX + suffix
    ctx.armature[ON_BODY_PROPERTY] = sorted(c for c, carrier in carriers.items()   # bound or skipped
                                            if carrier == ctx.armature and c not in effect_sources.BODY_COMPONENTS)
    kpose_home = None
    kpose_seen = {}     # (bone, group) -> rows so far: a repeated pair gets its own collection
    for entry in getattr(plan, "kpose", ()):           # the display-pose effects
        key = (entry.get("bone"), (entry.get("group") or "").lower())
        count = kpose_seen[key] = kpose_seen.get(key, 0) + 1
        if count > 1:
            entry["part"] = "_%d" % count
        if kpose_home is None:
            kpose_home = collection(effects, plan.blueprint + KPOSE_SUFFIX + suffix)
        lines.append(place_cue(ctx, entry, kpose_home, carriers, suffix))
    from . import effects_at_import
    effects_at_import.record(ctx.armature, [e for e in getattr(plan, "kpose", ())
                                            if e.get("at_import") and not e["skip"]])
    if kpose_home is not None and not kpose_home.children and not kpose_home.objects:
        bpy.data.collections.remove(kpose_home)
        kpose_home = None
    # The character's effect collections in the character's colour.
    from ..importer import finish
    tag = finish.colour_of(ctx.armature)
    for found in (home, cue_home, kpose_home):
        finish.paint(found, tag)
    for line in lines:
        if line:
            ctx.report.note("effect: " + line)
    unmapped, skipped = {}, {}
    for info in plan.materials.values():
        if info.status == effect_sources.SKIP:
            skipped.setdefault(info.master, []).append(info.name)
        elif info.status == "unmapped" or (info.status or "").endswith("(no template yet)"):
            unmapped.setdefault(info.master, []).append(info.name)
        elif info.status in ("no JSON", "chain incomplete"):
            ctx.report.warn(effect_sources.CATEGORY, "%s: %s, so its slots keep the imported material"
                                      % (info.name, info.status))
    for master, names in sorted(skipped.items()):
        ctx.report.note("effect: master %s skipped on purpose (a utility pass that draws nothing visible): %d material "
                        "instance(s) not drawn: %s" % (master, len(names), ", ".join(sorted(names))))
    for master, names in sorted(unmapped.items()):
        ctx.report.warn(effect_sources.CATEGORY, "master %s has no template in the master map: %d material "
                                  "instance(s) drawn with the %s placeholder: %s"
                                  % (master, len(names), placeholder.MATERIAL, ", ".join(sorted(names))))
    from . import particle_merge
    particle_merge.run(ctx)                                            # one object per renderer's particles
    placed = [o for o in bpy.data.objects if o.get(PLACED) and o.as_pointer() not in before]
    ctx.placer_objects = placed
    release_particle_meshes(ctx)
    from . import front_layer
    front_layer.route(ctx, ctx.scene)                                  # depth-test-off objects
    effect_fog.follow(ctx.scene)                                       # the Effect Fog checkbox
    from ..states import buff_states
    buff_states.register_list(ctx, plan.buff_states)
    return placed
