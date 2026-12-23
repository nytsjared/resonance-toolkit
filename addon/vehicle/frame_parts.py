"""A frame's own attachments: the exhaust trails and the funnels from the frame's blueprint, and the glider wings from
the vehicle table.

The game draws them through the blueprint's `OtherCase<N>` mesh components: the trails are `OtherCase1..3` on the
skeleton's `Bone_Prop001Trail01..03` sockets, each frame with its own trail meshes; the funnels are `OtherCase4/5` on
`Bone_Prop014/015`, with a relative transform and one clip. A character frame's blueprint is a child of the base
bike's: it inherits the base's components and overrides only what differs, so the chain is read from the base down,
the child's values over the parent's.

The wings are a decoration row of their own per frame (`wing` in the vehicle table): a mesh on `Bone_Prop001`, turned
half a turn, shown in game only while the bike soars or glides; its animation blueprint picks the clip, and the open
wings at rest are its `GlidingLoopNormal`, or its `GlidingIdle` where that clip scales the wing to nothing.

Each item is a set of models of their own (imported through the ordinary stages, as an accessory is), hung on the
bike's bone with the component's relative transform (`importer/attach.py`). An item is on or off per bike: turning it
on imports and places it, turning it off removes it. All start off: the game hides the trails and the wings until
it shows them while riding or gliding, and the funnels are left to the user.
"""

import json
from pathlib import Path

import bpy

from ..importer import attach, bp_overrides
from . import vehicle_import as build, vehicle_table as catalog

OWNER = "ww_vehicle_frame_part"         # on a part's armature: "<item>/<component>"
RECORD = "ww_frame_part_"               # on the bike, + item: 1 when the item is on
ITEMS = ("trails", "funnels", "wings")
ITEM_LABELS = {"trails": "Exhaust Trails", "funnels": "Funnels", "wings": "Glider Wings"}
ITEM_COMPONENTS = {"trails": ("OtherCase1", "OtherCase2", "OtherCase3"), "funnels": ("OtherCase4", "OtherCase5")}
GENERATED = "_GEN_VARIABLE"
CLASS_TYPE = "BlueprintGeneratedClass"
SCS_TYPE = "SCS_Node"
MAX_PARENTS = 8
WING_CLIPS = ("GlidingLoopNormal", "GlidingIdle")    # the wings open, as while gliding; the second when the first
                                                    # scales the wing to nothing (Nightveil Piercer's loops do)


def _read(root, package):
    path = Path(root) / (package + ".json")
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, list) else [data]


def _parent(exports):
    for export in exports:
        if isinstance(export, dict) and export.get("Type") == CLASS_TYPE:
            return bp_overrides.norm(export.get("Super") or export.get("SuperStruct"))
    return None


def blueprint_chain(root, blueprint):
    """[(package, exports)] from the topmost blueprint in the export down to `blueprint`."""
    chain, package = [], bp_overrides.norm(blueprint)
    while package and len(chain) < MAX_PARENTS:
        exports = _read(root, package)
        if exports is None:
            break
        chain.append((package, exports))
        package = _parent(exports)
    return list(reversed(chain))


def _vector(value, keys):
    return [float(value.get(k, 0.0)) for k in keys] if isinstance(value, dict) else None


def attach_points(root, blueprint):
    """{component: (parent component, socket or None)} from the SCS nodes of the blueprint and its parents."""
    found = {}
    for _package, exports in blueprint_chain(root, blueprint):
        for export in exports:
            props = export.get("Properties") or {} if isinstance(export, dict) else {}
            if isinstance(export, dict) and export.get("Type") == SCS_TYPE and props.get("InternalVariableName"):
                found[props["InternalVariableName"]] = (props.get("ParentComponentOrVariableName"),
                                                        props.get("AttachToName"))
    return found


def components(root, blueprint):
    """{component: {mesh, overrides, bone, location, rotation, scale, clip, hidden}} of the blueprint's mesh
    components, inherited values from its parents. Location in cm, rotation (Pitch, Yaw, Roll) in degrees."""
    attach_to = {name: socket for name, (_parent, socket) in attach_points(root, blueprint).items()}
    properties = {}
    for _package, exports in blueprint_chain(root, blueprint):
        for export in exports:
            if not isinstance(export, dict) or export.get("Type") == SCS_TYPE:
                continue
            props = export.get("Properties") or {}
            name = str(export.get("Name") or "")
            if name.endswith(GENERATED) and isinstance(props, dict):
                properties.setdefault(name[:-len(GENERATED)], {}).update(props)
    found = {}
    for name, props in properties.items():
        mesh = next((bp_overrides.norm(props[k]) for k in bp_overrides.MESH_KEYS if props.get(k)), None)
        if mesh is None:
            continue
        clip = ((props.get("AnimationData") or {}).get("AnimToPlay")
                if props.get("AnimationMode") == "EAnimationMode::AnimationSingleNode" else None)
        found[name] = {
            "mesh": mesh,
            "overrides": [bp_overrides.norm(o) for o in props.get(bp_overrides.OVERRIDES_KEY) or ()],
            "bone": attach_to.get(name),
            "location": _vector(props.get("RelativeLocation"), "XYZ"),
            "rotation": _vector(props.get("RelativeRotation"), ("Pitch", "Yaw", "Roll")),
            "scale": _vector(props.get("RelativeScale3D"), "XYZ"),
            "clip": bp_overrides.norm(clip),
            "hidden": bool(props.get("bHiddenInGame")),
        }
    return found


def wing_part(frame_row):
    """The frame's wing row as a component: (name, data with `transform` in the accessory form), or None."""
    wing = frame_row.get("wing") or {}
    if not wing.get("mesh"):
        return None
    anims = {a.rsplit("/", 1)[-1]: a for a in wing.get("anims") or ()}
    clips = [anims[name] for name in WING_CLIPS if name in anims]
    return "Wing", {"mesh": wing["mesh"], "bone": wing.get("socket"), "clip": clips[0] if clips else None,
                    "clips": clips,
                    "transform": (wing.get("transforms") or [{}])[0], "hidden": True}


def item_components(root, frame_row, item):
    """[(component, data)] of `item` on this frame, in component order; the ones the blueprint lacks left out."""
    if item == "wings":
        wing = wing_part(frame_row)
        return [wing] if wing is not None else []
    found = components(root, frame_row.get("blueprint"))
    return [(c, found[c]) for c in ITEM_COMPONENTS[item] if c in found]


def transform_of(data):
    """A component's relative transform in the form `attach.relative_matrix` takes."""
    if "transform" in data:
        return data["transform"]
    from ..effects import ue_space
    return {"location": data.get("location") or (0.0, 0.0, 0.0),
            "rotation_quat_xyzw": ue_space.rotator_quat(data.get("rotation") or (0.0, 0.0, 0.0)),
            "scale": data.get("scale") or (1.0, 1.0, 1.0)}


def on_bike(bike):
    """The armatures of every frame part hung on `bike`."""
    return [o for o in bpy.data.objects if o.type == "ARMATURE" and o.get(OWNER) and o.parent == bike]


def item_armatures(bike, item):
    return [o for o in on_bike(bike) if str(o.get(OWNER)).split("/")[0] == item]


def is_on(bike, item):
    return bool(item_armatures(bike, item))


def remove(bike, item, report):
    """Take the item off the bike. True when there was something to remove."""
    from ..core import remove_character
    found = item_armatures(bike, item)
    for armature in found:
        remove_character.run(armature, report)
    bike[RECORD + item] = 0
    return bool(found)


def place_item(bike, item, root, new_context, report, on_stage=None):
    """Import and place every component of `item` on the bike. `new_context(mesh path)` makes an import's context;
    `on_stage(prefix)` gives a `pipeline.run` progress callback whose line starts with `prefix`, or None. Returns
    (ok, message)."""
    from ..core import modifiers, pipeline
    remove(bike, item, report)
    frame_row = catalog.frame(root, int(bike.get(build.FRAME, 0) or 0))
    if frame_row is None:
        return False, "the bike's frame is not in the export's vehicle table"
    parts = item_components(root, frame_row, item)
    label = ITEM_LABELS[item]
    if not parts:
        return False, "%s has no %s" % (catalog.frame_label(frame_row, root), label.lower())
    placed = 0
    for number, (component, data) in enumerate(parts, start=1):
        mesh = catalog.package_file(root, data["mesh"], ".uemodel")
        name = "%s %s" % (label, component)
        if mesh is None:
            report.warn("setup", "%s: %s.uemodel is not in the export" % (name, data["mesh"].rsplit("/", 1)[-1]))
            continue
        ctx = new_context(mesh)
        pipeline.run(ctx, verbose=False, on_stage=on_stage("%s %d/%d" % (label, number, len(parts))) if on_stage else None)
        for category, message in ctx.report.warnings:
            report.warn(category, message)
        armature = getattr(ctx, "armature", None)
        if armature is None:
            report.warn("setup", "%s imported no armature" % name)
            continue
        armature[OWNER] = "%s/%s" % (item, component)
        attach.on_bone(bike, armature, data["bone"], transform_of(data), name, report)
        pose_clip(armature, root, data, name, report)
        modifiers.join_outlines(bike, [o for o in armature.children_recursive if o.type == "MESH"])
        placed += 1
    bike[RECORD + item] = 1 if placed else 0
    if not placed:
        return False, "no %s placed" % label.lower()
    return True, "%s placed on %s (%d)" % (label, bike.name, placed)


def collapsed(armature):
    """True when the armature's current pose scales a top bone to nothing (the mesh drawn as a point)."""
    bpy.context.view_layer.update()
    return any(pose_bone.parent is None and min(abs(v) for v in pose_bone.matrix.to_scale()) < 1e-4
               for pose_bone in armature.pose.bones)


def pose_clip(armature, root, data, name, report):
    """The component's clip on its armature, cyclic; of several (the wings), the first that does not scale the mesh
    to nothing."""
    clips = data.get("clips") or ([data["clip"]] if data.get("clip") else [])
    for index, clip in enumerate(clips):
        if not attach.idle(armature, catalog.package_file(root, clip, ".ueanim"), name, report):
            continue
        if index + 1 < len(clips) and collapsed(armature):
            report.note("setup: %s: %s scales it to nothing, so %s is used" % (
                name, clip.rsplit("/", 1)[-1], clips[index + 1].rsplit("/", 1)[-1]))
            continue
        return True
    return False


def toggle(bike, item, root, new_context, report, on_stage=None):
    """Turn `item` on (import and place) or off (remove). Returns (ok, message)."""
    if is_on(bike, item):
        remove(bike, item, report)
        return True, "%s removed from %s" % (ITEM_LABELS[item], bike.name)
    return place_item(bike, item, root, new_context, report, on_stage)


def recorded(bike):
    """The items the bike records as on, for Rebuild."""
    return [item for item in ITEMS if int(bike.get(RECORD + item, 0) or 0)]
