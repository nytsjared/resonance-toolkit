"""Prop clips a character clip starts, keyed on the character's timeline with their own notifies.

Two links bring a prop clip (`Effects/analysis/DataGaps_2026-11.md` Part 1.2):

* **Follow maps** -- a blueprint component's anim blueprint (Kuro `AnimGraphNode_ExtraFollowAnims`, class default object
  `ExtraRibbonAnims`) plays the mapped prop sequence while the character plays the sequence named by the key (Calbrena's
  snake: `Attack04` -> `ECalbrenaSnakeMd10011/BaseAnim/Attack04`). The extractor writes the map into
  `<BP>.ww_attachments.json` `follow` and the prop sequences into the clip folders' `WW_Notifies.json` (role `follow`). Here the prop
  sequence plays on the placed component's armature from the frame the character's sequence starts (a montage: each
  segment's start, `startPos - animStartTime`), synced (native; Expected: same start, same clock), with no extrapolation
  (the component is at rest outside it).
* **Effect props** -- a skeletal-mesh DataAsset's `AnimationRef` (Jinxi's dragon): `placer.own_animation` already plays it
  from the notify's on frame on the placed copy.

Either way the prop clip's own notifies then run through `notifies.place` on the prop's armature (`nested`): its effects on
the prop's sockets, its material controllers on the prop's materials (`clip_states.controller` with the prop's slots and,
for a component, `(blueprint, component)` so a filter naming the component reaches it), all under the character clip:
Remove Clip Effects takes them away with it (`remove`).
"""

import bpy

from ..core import export_layout, json_read, naming
from ..effects import effect_sources

TRACK_MARK = " <- "           # NLA track name: `<prop clip> <- <character clip>`
ROOT_CONSTRAINT = "WW Follow Root <- %s"    # on a component's armature: the character's root over a follow clip
ROOT_PREFIX = "WW Follow Root <- "
FOLLOW_VISIBILITY = "ww_follow_visibility"  # on a component's mesh: the clip whose follow keyed its visibility
HIDE_MESH = "TsAnimNotifyStateHideMesh_C"   # a montage's component visibility window: ChildMeshName, Hide


def hide_windows(animation, start):
    """{component: [(on frame, off frame or None, shown)]} of the clip's `TsAnimNotifyStateHideMesh_C` notifies
    (Calbrena's `AM_Burst`: `OtherCase3`, the snake, shown 0-2.63 s; the gun 0.08-5.04 s; the wing 5.56-8.73 s)."""
    found = {}
    for notify in animation.get("notifies") or []:
        if notify.get("class") != HIDE_MESH:
            continue
        properties = notify.get("properties") or {}
        component = properties.get("ChildMeshName")
        if not component:
            continue
        # From the times: a window starting a hair before 0 (the snake's, -0.0001 s) has no frame in the file.
        rate = float(animation.get("frameRate") or 30.0)
        on = start + max(0.0, float(notify.get("time") or 0.0)) * rate
        end = notify.get("endTime")
        off = start + float(end) * rate if end is not None else None
        found.setdefault(component, []).append((on, off, not bool(properties.get("Hide"))))
    return found


def follow_maps(root, blueprint):
    """[{component, animClass, clips {character sequence: prop sequence package}}] of the blueprint's attachments file
    (`<BP>.ww_attachments.json` through the index)."""
    if not root or not blueprint:
        return []
    path = export_layout.attachments_of(root, str(blueprint))
    data = json_read.load(path) if path is not None else None
    return [m for m in (data or {}).get("follow") or [] if isinstance(m, dict) and m.get("clips")]


def sequence_starts(animation, key, rate):
    """[(character sequence name, frame offset in the clip, play rate)] the clip plays: a sequence itself at 0; a montage
    each of its slots' segments at `startPos - animStartTime / playRate`."""
    segments = [s for slot in animation.get("slots") or [] for s in slot.get("segments") or []]
    if not segments:
        return [(effect_sources.leaf(key), 0.0, 1.0)]
    found = []
    for segment in segments:
        play = float(segment.get("playRate") or 1.0) or 1.0
        at = float(segment.get("startPos") or 0.0) - float(segment.get("animStartTime") or 0.0) / play
        found.append((effect_sources.leaf(segment.get("sequence") or ""), at * rate, play))
    return found


def component_parts(armature, component):
    """(the component's own armature or None, its placed meshes, its mesh package) -- placed by Import Blueprint Meshes."""
    from ..states import state_list
    meshes = state_list.part_meshes(armature, component)
    carrier = next((m.parent for m in meshes if m.parent is not None and m.parent.type == "ARMATURE"
                    and m.parent != armature), None)
    package = next((m.get("ww_mesh") for m in meshes if m.get("ww_mesh")), None)
    return carrier, meshes, package


def play(ctx, prop, clip, on, anim):
    """Import `clip` (.ueanim) on the prop armature as an NLA strip from frame `on`, nothing outside it. The action or
    None (reported)."""
    from . import anim_import
    path = effect_sources.package_file(effect_sources.root_of(ctx), clip, ".ueanim")
    if path is None or not path.is_file():
        ctx.report.note("effect: %s: %s is not in the export, so it stays at rest" % (prop.name, effect_sources.leaf(clip)))
        return None
    # The prop's own action holds the root constraints' influence keys of earlier segments: the import replaces it,
    # so it goes back once the clip is on its strip.
    data = prop.animation_data
    kept = (data.action, data.action_slot) if data is not None and data.action is not None else None
    if kept is not None and not all(channel.startswith('constraints["%s' % ROOT_PREFIX)
                                    for channel, _index in anim_import.channels_of(kept[0])):
        kept = None                     # an action of its own, not the influence keys: the clip replaces it
    action = anim_import.import_one(prop, path)
    if action is None or (kept is not None and action == kept[0]):
        ctx.report.warn(effect_sources.CATEGORY, "%s: UEFormat imported nothing from %s" % (prop.name, path.name))
        return None
    first = float(action.frame_range[0])
    prop.animation_data.action = None
    track = prop.animation_data.nla_tracks.new()
    track.name = effect_sources.leaf(clip) + TRACK_MARK + anim
    strip = track.strips.new(action.name, int(round(on)), action)
    strip.frame_start_ui = on
    strip.action_frame_start = first
    strip.extrapolation = "NOTHING"
    action.use_fake_user = False
    if kept is not None:
        prop.animation_data.action = kept[0]
        if kept[1] is not None:
            prop.animation_data.action_slot = kept[1]
    return action


def run(ctx, armature, data, animation, key, start, rate, home, place):
    """The follow-map prop clips of one character clip: played on the components (Import Animation) and, with `place`
    (`notifies.place`, Import Effects), their notifies placed. The components' earlier follow state is
    cleared first (`clear`): one clip's prop motion at a time, and running again does not add a second copy. Returns
    the objects placed."""
    anim = effect_sources.leaf(key)
    blueprint = armature.get(effect_sources.BLUEPRINT_PROPERTY)
    maps = follow_maps(ctx.export_root, blueprint)
    windows = hide_windows(animation, start)
    placed = []
    if not maps and not windows:
        return placed
    clear(ctx, armature, sorted({m.get("component") for m in maps} | set(windows)))
    for name, offset, rate_scale in sequence_starts(animation, key, rate):
        for entry in maps:
            clip = (entry.get("clips") or {}).get(name)
            if not clip:
                continue
            component = entry.get("component")
            where = "follow %s: %s plays %s" % (component, name, effect_sources.leaf(clip))
            prop, meshes, package = component_parts(armature, component)
            if prop is None:
                ctx.report.note("effect: %s: the component is not placed with its own armature (Import Blueprint "
                                "Meshes), not played" % where)
                continue
            if abs(rate_scale - 1.0) > 1e-3:
                ctx.report.note("effect: %s: the segment plays at rate %.3f, the prop clip at 1 (not scaled)"
                                % (where, rate_scale))
            on = start + offset
            action = play(ctx, prop, effect_sources.norm(clip), on, anim)
            if action is None:
                continue
            off = on + float(action.frame_range[1] - action.frame_range[0])
            follow_root(prop, armature, start, on, off, anim)
            hidden = [m for m in meshes if not m.get("ww_visible_default", True)] if component not in windows else []
            if hidden:
                # Expected, not in the data: the game shows a hidden component while it follows (Calbrena's snake and
                # wings are hidden in BP_Calbrena and seen in her attacks; no notify of the clip shows them). The keys
                # drive Disable in Viewports and render; the eye the placer turned off is turned back on.
                from . import clip_states
                for mesh in hidden:
                    clip_states.key_hidden(mesh, ([(start, True)] if on > start else []) + [(on, False), (off, True)])
                    mesh[FOLLOW_VISIBILITY] = anim
                    show_eye(ctx, mesh)
            ctx.report.note("effect: %s on %s from frame %.2f to %.2f, from the character's root%s" % (
                where, prop.name, on, off,
                "; shown over its whole clip (hidden by its blueprint, and this clip has no HideMesh window for it: "
                "Expected; its montage has the game's windows)" if hidden else
                "; shown by the clip's HideMesh windows" if component in windows else ""))
            if place is not None:
                placed += nested(ctx, prop, meshes, package, effect_sources.norm(clip), on, data, home, anim, place,
                                 (blueprint, component), where)
    key_windows(ctx, armature, windows, start, anim)
    return placed


def key_windows(ctx, armature, windows, start, anim):
    """The clip's HideMesh windows keyed on the components: their blueprint visibility from the clip's start, shown or
    hidden over each window, back to the blueprint's after it."""
    from . import clip_states
    for component, spans in windows.items():
        _prop, meshes, _package = component_parts(armature, component)
        if not meshes:
            ctx.report.note("effect: HideMesh %s: the component is not in the scene (Import Blueprint Meshes), not "
                            "keyed" % component)
            continue
        default_hidden = not meshes[0].get("ww_visible_default", True)
        keys = [(start, default_hidden)]
        for on, off, shown in sorted(spans, key=lambda s: s[0]):
            keys.append((on, not shown))
            if off is not None:
                keys.append((off, default_hidden))
        keys = sorted(dict(keys).items())                  # one key per frame, the later write wins
        for mesh in meshes:
            clip_states.key_hidden(mesh, keys)
            mesh[FOLLOW_VISIBILITY] = anim
            show_eye(ctx, mesh)
        ctx.report.note("effect: HideMesh %s: %s" % (component, ", ".join(
            "%s %.2f-%s" % ("shown" if shown else "hidden", on, "%.2f" % off if off is not None else "end")
            for on, off, shown in spans)))


def clear(ctx, armature, components):
    """Every follow strip, root constraint and follow visibility key on these components, whatever the clip; a hidden
    component back to hidden (its blueprint)."""
    from bpy_extras import anim_utils
    from . import notifies
    for component in components:
        prop, meshes, _package = component_parts(armature, component)
        if prop is not None and prop.animation_data is not None:
            data = prop.animation_data
            bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot) if data.action else None
            for constraint in [c for c in prop.constraints if c.name.startswith(ROOT_PREFIX)]:
                path = 'constraints["%s"].influence' % constraint.name
                for curve in [c for c in (bag.fcurves if bag is not None else []) if c.data_path == path]:
                    bag.fcurves.remove(curve)
                prop.constraints.remove(constraint)
            for track in [t for t in data.nla_tracks if TRACK_MARK in t.name]:
                actions = [s.action for s in track.strips if s.action is not None]
                data.nla_tracks.remove(track)
                for action in actions:
                    if action.users == 0:
                        bpy.data.actions.remove(action)
        for mesh in [m for m in meshes if FOLLOW_VISIBILITY in m]:
            notifies.clear_visibility_keys(mesh)
            del mesh[FOLLOW_VISIBILITY]
            if not mesh.get("ww_visible_default", True):
                mesh.hide_render = True
                for layer in ctx.scene.view_layers:
                    try:
                        mesh.hide_set(True, view_layer=layer)
                    except RuntimeError:
                        pass


def remove_for(scene, anim):
    """Everything the character clip `anim` started on blueprint components, whichever character: the follow strips,
    the root constraints with their influence keys, the follow visibility keys (a component hidden by its blueprint
    hidden again). Returns how many objects were touched."""
    from bpy_extras import anim_utils
    from . import notifies
    touched = 0
    constraint_name = ROOT_CONSTRAINT % anim
    for obj in list(bpy.data.objects):
        changed = False
        data = obj.animation_data
        if data is not None:
            for track in [t for t in data.nla_tracks if t.name.endswith(TRACK_MARK + anim)]:
                actions = [s.action for s in track.strips if s.action is not None]
                data.nla_tracks.remove(track)
                changed = True
                for action in actions:
                    if action.users == 0:
                        bpy.data.actions.remove(action)
        # One constraint per segment that played a prop clip: `<name>`, `<name>.001`, ...
        for constraint in [c for c in getattr(obj, "constraints", ()) if naming.strip_suffix(c.name) == constraint_name]:
            bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot) \
                if data is not None and data.action is not None else None
            path = 'constraints["%s"].influence' % constraint.name
            for curve in [c for c in (bag.fcurves if bag is not None else []) if c.data_path == path]:
                bag.fcurves.remove(curve)
            obj.constraints.remove(constraint)
            changed = True
        if obj.get(FOLLOW_VISIBILITY) == anim:
            notifies.clear_visibility_keys(obj)
            del obj[FOLLOW_VISIBILITY]
            if not obj.get("ww_visible_default", True):
                obj.hide_render = True
                for layer in scene.view_layers:
                    try:
                        obj.hide_set(True, view_layer=layer)
                    except RuntimeError:
                        pass
            changed = True
        touched += changed
    return touched


def follow_root(prop, owner, start, on, off, anim):
    """The component's armature at the character's root over [on, off]: a Copy Transforms on the character's armature
    with its influence keyed on there, off outside (the component stays on its socket). A follow clip is authored in
    the owner's root space, not the socket's: Calbrena's snake on `WeaponProp06` drifts 4-5 m away over `Burst01`,
    at her root it stays within 0.3 m of her arms and neck, coiled on her as in the game."""
    constraint = prop.constraints.new("COPY_TRANSFORMS")
    constraint.name = ROOT_CONSTRAINT % anim
    constraint.target = owner
    path = 'constraints["%s"].influence' % constraint.name
    for frame, value in ([(start, 0.0)] if on > start else []) + [(on, 1.0), (off, 0.0)]:
        constraint.influence = value
        prop.keyframe_insert(path, frame=frame)
    from bpy_extras import anim_utils
    data = prop.animation_data
    bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot) if data and data.action else None
    for curve in (bag.fcurves if bag is not None else []):
        if curve.data_path == path:
            for point in curve.keyframe_points:
                point.interpolation = "CONSTANT"


def show_eye(ctx, obj):
    """The object's eye on in every view layer (its visibility is keyed from now on)."""
    for layer in ctx.scene.view_layers:
        try:
            obj.hide_set(False, view_layer=layer)
        except RuntimeError:
            pass        # excluded from that layer


def nested(ctx, prop, meshes, package, clip, on, data, home, anim, place, component, where):
    """Place one prop clip's notifies (entry `clip` of the character clip's file `data`, else of the prop clip's own
    folder file) on `prop` from frame `on`. [] when it has none."""
    from . import notifies
    root = effect_sources.root_of(ctx)
    entry = notifies.animation_of(data, clip) if data else None
    if entry is None:
        own, _note = notifies.read(root, clip)
        entry = notifies.animation_of(own, clip) if own else None
    if entry is None:
        ctx.report.note("effect: %s: %s has no entry in %s (export the component with its follow map), its "
                        "notifies are not placed" % (where, effect_sources.leaf(clip), notifies.FOLDER_FILE))
        return []
    if not entry.get("notifies"):
        return []
    model = effect_sources.package_file(root, package, ".uemodel") if package else None
    rate = float(entry.get("frameRate") or 30.0)
    frames = (on, on + float(entry.get("length") or 0.0) * rate)
    target = {"meshes": list(meshes), "model": model, "component": component, "anim": anim,
              "home": home, "label": "%s_%s" % (component[1] if component else effect_sources.leaf(package or prop.name),
                                effect_sources.leaf(clip)),
              "key": clip}
    return place(ctx, prop, None, root, frames, nested=target) or []
