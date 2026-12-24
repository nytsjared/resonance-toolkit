"""Effects started by animation notifies, placed when Import Animation brings a clip in, their
visibility keyed on the clip's frames.

The addon reads the clip's own `<clip folder>/WW_Notifies.json` (the FModel fork's, one per animation folder;
`core/export_layout.py`), and the packages they name. Placement, Niagara and materials are the placer's;
what this module adds is the timeline:

* effects attached to a socket are placed while the armature shows its rest pose (the placer's
  bone frame is the rest frame), then the pose comes back.
* effects the game does not attach are placed the same way, then left in world space where the
  socket was on the notify's frame.
* `hide_viewport` and `hide_render` are keyed, constant: hidden at the clip's start, on at the
  notify (+ the DataAsset's delay), off at its end or lifetime, or a burst particle's death.
  `hide_viewport` stands in for the eye, which cannot be keyed.

Bullets, visibility notifies, the weapon's notifies and material controllers come through `bullets` and
`clip_states`;
a ghost notify builds only its materials. The report goes into the character's
`WW_Setup_Report_<Char>`, one section per animation. Values over a particle's age (the placer's
`ages`) are used here only, not for cues.
"""

import functools
import math
from pathlib import Path
from types import SimpleNamespace

import bpy
from mathutils import Matrix

from . import bullets, clip_states
from ..shading import heart
from ..core import export_layout, json_read, multi, naming, paths, prefs, report as report_module
from ..effects import placer, effect_materials, effect_sources, effects_at_import, ue_space
from ..ui.stepped import Stepped as _Stepped

FOLDER_FILE = export_layout.NOTIFIES_FOLDER_FILE        # one per clip folder
ANIM_SUFFIX = "_Anim"           # `Effects/<BP>_Anim/<action>/<frame>_<group>`
FORMAT, VERSION = "wuwa.notifies", 1
EFFECT, MATERIAL_CONTROLLER, VISIBILITY = "effect", "materialController", "visibility"
GHOST_KIND = "ghost"            # AnimNotifyStateGhost: materials only
OBJECT_PREFIX = "N"
UEANIM = ".ueanim"
SECTION = "== Notifies: %s =="


# ---------------------------------------------------------------------- the file

def parse(path):
    """One notifies file: (the parsed file, a note or None)."""
    path = Path(path)
    if not path.is_file():
        return None, "no %s" % path.name
    data = json_read.load(path)
    if not isinstance(data, dict) or data.get("format") != FORMAT             or data.get("version") != VERSION:
        return None, ("%s is not %s version %d (%s %s), so it is skipped"
                      % (path.name, FORMAT, VERSION, (data or {}).get("format") if isinstance(
                          data, dict) else None, (data or {}).get("version")
                         if isinstance(data, dict) else None))
    return data, None


def read(root, key=None):
    """The notifies file for clip package `key`: (the parsed file, a note or None). The clip's folder file
    (`WW_Notifies.json`); for an export in the old layout, the note to export again."""
    if root is None:
        return None, "no export root, so no notify effects are placed"
    folder_note = None
    if key:
        folder = export_layout.notifies_folder_file(root, key)
        if folder is not None and folder.is_file():
            data, folder_note = parse(folder)
            if data is not None:
                return data, None
    if export_layout.old_layout(root):
        return None, export_layout.OLD_LAYOUT_HINT
    return None, folder_note or ("no %s beside the clip, so no notify effects are placed (run Essentials > Rebuild timings in "
                                 "the FModel fork)" % FOLDER_FILE)


def all_animations(root, under=None):
    """[(package, entry)] of every clip in the folder files below `under` (default the whole export)."""
    found, seen = [], set()
    for path in export_layout.notifies_files(root, under):
        data, _note = parse(path)
        for package, animation in ((data or {}).get("animations") or {}).items():
            if package.lower() not in seen and isinstance(animation, dict):
                seen.add(package.lower())
                found.append((package, animation))
    return found


def stamp(root, under=None):
    """What `all_animations` reads, as a cache key: every file with its time."""
    return tuple((str(p), p.stat().st_mtime) for p in export_layout.notifies_files(root, under))


def package_of(root, path):
    """`Client/Content/Aki/.../Hold01` for a file under the export root, or None."""
    try:
        relative = Path(path).relative_to(root)
    except ValueError:
        return None
    return relative.with_suffix("").as_posix()


def animation_of(data, key):
    found = (data.get("animations") or {})
    if key in found:
        return found[key]
    return next((a for k, a in found.items() if k.lower() == key.lower()), None)


def belongs(armature, animation):
    """The placer's rule: the animation's skeleton sits in the imported model's folder."""
    from ..states import state_switch
    model = state_switch.model_path_of(armature)
    root = paths.find_export_root(model) if model is not None else None
    skeleton = animation.get("skeleton") or ""
    if root is None or not skeleton:
        return False
    return (package_of(root, model.parent) or "").lower() == skeleton.rsplit("/", 1)[0].lower()


# ---------------------------------------------------------------------- visibility

def window(notify, step, start, rate):
    """When a notify's effect shows: (on frame, off frame or None, why it goes off)."""
    effect = notify["effect"]
    timing = effect.get("timing") or {}
    delay = step["delay"] * rate
    plan = step["particle"]
    lifetime = timing.get("lifetime")
    lasts = (lifetime * rate if isinstance(lifetime, (int, float)) and timing.get("loops") is False
             else None)
    # The group's lifetime timer starts when the group spawns (`EffectLifeTime.SetTime`), not when a delayed
    # DataAsset or a later particle of it starts; at its end the whole effect is hidden.
    if notify.get("state") and effect.get("playOnEnd"):
        spawned = start + notify["endFrame"]
        on = spawned + delay
        off, why = (spawned + lasts, "effect lifetime") if lasts else (None, None)
    else:
        spawned = start + notify["frame"]
        on = spawned + delay
        off, why = None, None
        if notify.get("state") and notify.get("endFrame") is not None:
            # The state's end stops the effect; without `fasterStop` it first plays its EndTime.
            tail = timing.get("endTime") if effect.get("fasterStop") is False else None
            tail = tail * rate if isinstance(tail, (int, float)) and tail > 0 else 0.0
            off, why = start + notify["endFrame"] + tail, "notify end" + (" + EndTime" if tail else "")
        if lasts and (off is None or spawned + lasts < off):
            off, why = spawned + lasts, "effect lifetime"
    # The DataAsset's own lifetime (its `EffectLifeTime`), from its own start after the group's delay.
    own = step.get("asset_life")
    if isinstance(own, (int, float)) and own > 0:
        ends = spawned + ((step.get("asset_delay") or 0.0) + own) * rate
        if off is None or ends < off:
            off, why = ends, "DataAsset lifetime %.2f s" % own
    if plan is not None and (plan["burst"] or plan.get("particle_life")) and plan["lifetime"]:
        # A particle that spawns some time after the system also dies that much later.
        dies = on + (plan["lifetime"] + step.get("spawn_offset", 0.0)) * rate
        if off is None or dies < off:
            off, why = dies, "particle lifetime %.2f s" % plan["lifetime"]
    if off is not None and off < on:
        # Hidden before it would spawn (a late particle of a group that ends first): never shown.
        off, why = on, (why or "") + ", before it spawns: not shown"
    return on, off, why or "on to the end of the animation (the effect loops or its lifetime " \
                           "is unknown)"


def stop_frame(notify, start):
    """The frame a state notify stops its effect (its end), else None (the effect runs out by itself). A bullet's
    effect stops at its `stopFrame`; its end phase plays after that."""
    if notify.get("stopFrame") is not None:
        return start + notify["stopFrame"]
    if notify.get("state") and notify.get("endFrame") is not None and not notify["effect"].get("playOnEnd"):
        return start + notify["endFrame"]
    return None


TAKEOVER_PROPERTY = "ww_takeover"      # on a main-character mesh hidden by a clip's instance: the clip


def related_module():
    from ..effects import related
    return related


def own_model(armature, item):
    """A mesh DataAsset of the character's own model folder (an instance of it, not a prop)."""
    from ..importer import finish
    model = finish.model_of(armature)
    if not model:
        return False
    folder = Path(model).parent.as_posix().lower()
    mesh = effect_sources.norm(item.get("mesh") or "") or ""
    return bool(mesh) and folder.endswith(mesh.rsplit("/", 1)[0].lower())


def main_meshes(armature):
    """The main character's own part meshes (not placed effects or attachments)."""
    return [o for o in armature.children_recursive if o.type == "MESH" and not o.get(placer.PLACED)]


def key_visibility(objects, start, on, off):
    """Key `objects` hidden at the clip's start, shown at `on`, hidden again at `off`; constant. Empties (an effect's
    pivot and facing) get no keys: they never render, and an animated object costs time on every frame whatever its
    keys, so keying them only slowed playback. The curves are written whole (one write per curve, not one key insert
    per key and object): a later key on the same frame replaces an earlier one, as a key insert does."""
    from bpy_extras import anim_utils
    keys = {}
    for frame, hidden in ([(start, True)] if on > start else []) + [(on, False)] +             ([(off, True)] if off is not None else []):
        keys[float(frame)] = 1.0 if hidden else 0.0
    ordered = sorted(keys.items())
    coords = [v for pair in ordered for v in pair]
    last = bool(keys[max(keys)] if off is None else keys[float(off)])      # the flags as the last insert left them
    for obj in objects:
        if obj.type == "EMPTY":
            continue
        data = obj.animation_data or obj.animation_data_create()
        if data.action is None:
            data.action = bpy.data.actions.new(obj.name + "Action")
        if data.action_slot is None:
            slot = data.action.slots.new(id_type="OBJECT", name=obj.name)
            data.action_slot = slot
        bag = anim_utils.action_ensure_channelbag_for_slot(data.action, data.action_slot)
        for path in ("hide_viewport", "hide_render"):
            curve = bag.fcurves.find(path)
            if curve is None:
                curve = bag.fcurves.new(path)
                group = bag.groups.get("Object Transforms") or bag.groups.new("Object Transforms")
                curve.group = group
            merged = {p.co[0]: p.co[1] for p in curve.keyframe_points}
            if merged:
                merged.update(keys)
                pairs = sorted(merged.items())
                points = [v for pair in pairs for v in pair]
            else:
                points = coords
            curve.keyframe_points.clear()
            curve.keyframe_points.add(len(points) // 2)
            curve.keyframe_points.foreach_set("co", points)
            curve.keyframe_points.foreach_set("interpolation", [0] * (len(points) // 2))     # CONSTANT
            curve.update()
        obj.hide_viewport = obj.hide_render = last


# ---------------------------------------------------------------------- effect fog

def fog_prefix(armature, anim):
    return "anim|%s|%s|" % (armature.name, anim)


def timed_fog(ctx, armature, notify, entry, anim, tag, start, rate):
    """A notify's effect fog, on from its placement: spawn and stop (scene seconds) from the notify's window."""
    from ..effects import effect_fog
    on, off, _why = window(notify, {"delay": entry.get("delay") or 0.0, "particle": None}, start, rate)
    if notify.get("stopFrame") is not None:
        off = start + notify["stopFrame"]          # a bullet's effect is stopped here; its end phase follows
    render = ctx.scene.render
    fps = render.fps / render.fps_base
    record = effect_fog.register(ctx, effect_fog.NOTIFY, fog_prefix(armature, anim) + tag, armature.name,
                                 entry["fog"], spawn=on / fps, stop=off / fps if off is not None else None,
                                 active=True)
    return "effect fog %s%s" % (entry["fog"]["name"], "" if record is not None else " not built")


# ---------------------------------------------------------------------- the run

def context_for(armature, root, shader_blend, compendium_blend):
    """What the placer's functions read from a SetupContext."""
    character = multi.character_of(armature) or naming.strip_suffix(armature.name)
    return SimpleNamespace(
        scene=bpy.context.scene, armature=armature, export_root=root, placer_root=None,
        shader_blend=paths.to_path(shader_blend), compendium_blend=paths.to_path(compendium_blend),
        character=character, report=report_module.Report(), json={},
        place_sprites=True,                 # notify effects always place their sprites
        animate_materials=bool(getattr(bpy.context.scene, "ww_animate_materials", False)),
        material_age=getattr(bpy.context.scene, "ww_material_age", "SPAWN"),
        decal_age=float(getattr(bpy.context.scene, "ww_decal_age", 0.4663)),
        placer=SimpleNamespace(blueprint=None, materials={}, templates={}))


def run(armature, anim_path, frames, shader_blend=None, compendium_blend=None, pick=None, on_step=None,
        as_blocks=False):
    """`run_steps` run at once; `on_step(label, fraction)`: a progress line (one step per notify, then the
    finishing)."""
    from ..core import steps
    return steps.run_through(run_steps(armature, anim_path, frames, shader_blend, compendium_blend, pick, as_blocks),
                             _OnStep(on_step) if on_step is not None else None)


class _OnStep:
    """An `on_step(label, fraction)` callback as a progress (`core/steps.py run_through`)."""

    def __init__(self, on_step):
        self.step = on_step


@json_read.cached_steps
def run_steps(armature, anim_path, frames, shader_blend=None, compendium_blend=None, pick=None, as_blocks=False):
    """Place the clip's notify effects after Import Animation's bake. `frames` is the baked action's (start, end).
    `pick` (an effect block, `effect_blocks.add`): one system of one notify only, see `place`. Returns the objects
    placed. A job (`core/steps.py`): yields a progress line per notify, then the finishing.

    `as_blocks` (what Import Effects does, the "as in game" recipe, `recipes`): the placed effects become effect blocks
    and the controllers the clip plays on the character state blocks, and the recipe is recorded. Without it the
    placement stage's result stays as it is: every object and material keyed on the clip's frames (what the blocks
    are made from, and what the placement's own checks read)."""
    from ..core import prefs
    # A synthetic pick (a cue's or display-pose effect) names no real clip file, so it brings its export root.
    root = pick["root"] if pick is not None and pick.get("root") is not None else paths.find_export_root(anim_path)
    shader_blend = shader_blend or prefs.shader_blend()
    compendium_blend = compendium_blend or prefs.compendium_blend()
    ctx = context_for(armature, root, shader_blend, compendium_blend)
    ctx.as_blocks = bool(as_blocks) and pick is None
    anim = pick["label"] if pick else Path(anim_path).stem
    from ..core import timing
    if ctx.as_blocks:
        from . import state_blocks
        earlier = [b for b, e in state_blocks.registry(armature).items() if e.get("clip") == anim]
        if earlier:
            from ..core import steps
            steps.cancel_note("The earlier import of this clip's effects was removed at the start and cannot be "
                              "brought back: run Import Effects again to get it.")
        for block_id in earlier:
            state_blocks.remove(armature, block_id, [])          # an earlier Import Effects of the same clip
    try:
        placed = yield from place_steps(ctx, armature, anim_path, root, frames, pick=pick)
        timing.mark("placement")
        yield "merging the particles", 0.9
        from ..effects import particle_merge
        particle_merge.run(ctx)                             # one object per renderer's particles
        timing.mark("merge")
        # Placement itself can remove objects (a replaced copy, a dropped duplicate), not only the merge: reading a
        # removed object's name raises ReferenceError, so every later step gets only the live ones.
        placed = [o for o in placed if o is not None and particle_merge.alive(o)]
        placer.release_particle_meshes(ctx)                 # drop the pristine particle meshes
        if pick is None:
            # Animated material copies cost the viewport dearly (Kmola R1b01_01: 4.3 fps, 21.5 with attributes): the
            # placed objects carry the material curves as attributes instead (effect_blocks.materials_to_attributes).
            from . import effect_blocks
            share_materials(ctx, placed)                    # first: a shared copy's keys move with it, wired once
            moved, kept = effect_blocks.materials_to_attributes(placed)
            if moved or kept:
                ctx.report.note("effect: %d material input curve(s) moved to object attributes (%d left on the "
                                "materials)" % (moved, kept))
            share_materials(ctx, placed)                    # again: copies whose keys only that step could move
            timing.mark("attributes")
        if ctx.as_blocks:
            from . import effect_blocks, recipes
            lines = []
            effect_blocks.from_clip(armature, anim, lines)
            for line in lines:
                ctx.report.note("effect: blocks: " + line)
            recipes.clip_recorded(armature, anim)
            timing.mark("blocks")
        from ..shading import distortion
        from ..effects.masters import distortion_mp, refraction_mp
        from ..effects import front_layer
        scene = bpy.context.scene
        front_layer.route(ctx, scene)                   # depth-test-off objects to the front layer
        from ..shading import black_hole
        black_hole.scene_state(scene, ctx.report)       # a clip instance's star changes the black-hole state
        if any(o.get(refraction_mp.TWIN_OF) for o in scene.objects) or \
                distortion_mp.present(scene):
            # A distortion twin or a distortion-only object turns the Distortion
            # layer and switch on.
            distortion.scene_state(bpy.context.scene, ctx.report)
        from ..effects import effect_fog
        effect_fog.follow(scene)                        # the Effect Fog checkbox
        from ..shading import shader_assets
        shader_assets.complete(ctx)                     # groups the effects appended: their images from the export
        timing.mark("scene state")
        return placed
    finally:
        hidden = getattr(ctx, "hidden_home", None)
        if hidden is not None:
            hidden.show()
            ctx.hidden_home = None
        write_section(ctx, anim)


def follow_only(armature, anim_path, frames):
    """Import Animation without its effects: only the prop clips the clip starts on the placed blueprint components
    (`follow_clips`, motion, root constraint and visibility; no notifies placed). Returns nothing."""
    root = paths.find_export_root(anim_path)
    key = (package_of(root, anim_path) or "") if root is not None else ""
    data, _note = read(root, key)
    if data is None:
        return
    animation = animation_of(data, key)
    if animation is None:
        return
    from ..core import prefs
    ctx = context_for(armature, root, prefs.shader_blend(), prefs.compendium_blend())
    from . import follow_clips
    try:
        follow_clips.run(ctx, armature, data, animation, key, frames[0], float(animation.get("frameRate") or 30.0),
                         None, None)
    finally:
        if ctx.report.notes or ctx.report.warnings:
            write_section(ctx, effect_sources.leaf(key))


def place(ctx, armature, anim_path, root, frames, nested=None, pick=None):
    """`place_steps` run at once."""
    from ..core import steps
    return steps.run_through(place_steps(ctx, armature, anim_path, root, frames, nested, pick))


def place_steps(ctx, armature, anim_path, root, frames, nested=None, pick=None):
    """The clip's notifies on `armature`, as a job (`core/steps.py`): yields a progress line per notify. `nested` (`follow_clips.nested`): a prop clip the character clip started, on
    the prop's armature -- `key` its package, `meshes` / `model` / `component` the prop's parts for its controllers,
    `anim` the character clip (keys and removal), `home` / `label` where its effects go. A nested clip starts no
    further prop clips and keys no weapon, ghost or component visibility.
    `pick` (an effect block, `effect_blocks.add`): only the effect notify `index`, only its group's entry `entry` (one
    system), on `socket` when given (the user's pick), into `home` / `label`; nothing else of the clip (no controllers,
    bullets, visibility, weapon, prop clips). A pick's `index` may name one bullet of a skill notify (`<index>.b<n>`,
    `<index>.h<n><m>`, as `bullets.notifies_for` numbers them). A pick with its own `animation` (a cue's or a
    display-pose effect, `effect_blocks.add`) places that one-notify clip instead of reading the export's, at the
    pick's `local` transform."""
    synthetic = pick is not None and pick.get("animation") is not None
    key = nested["key"] if nested else (pick["key"] if synthetic else package_of(root, anim_path) or "")
    if synthetic:
        animation = pick["animation"]
    else:
        data, note = read(root, key)
        if data is None:
            ctx.report.note("effect: " + note)
            return []
        animation = animation_of(data, key)
    if animation is None:
        ctx.report.note("effect: %s has no entry in its folder's %s, so no notify effects are placed (run "
                        "Essentials > Rebuild timings in the FModel fork)" % (key or Path(anim_path).name, FOLDER_FILE))
        return []
    if nested is None and not synthetic and not belongs(armature, animation):
        ctx.report.note("effect: %s plays on %s, not on %s's model, so its notifies are not "
                        "placed" % (effect_sources.leaf(key), animation.get("skeleton"), ctx.character))
        return []
    rate = float(animation.get("frameRate") or 30.0)
    start = frames[0]
    body = (key + UEANIM).lower()

    chosen = []
    controllers = []        # (controller package, clip frame, where, end frame or None), keyed after the placement
    weapon_notifies = []    # (notify, where): the weapon's hides and socket changes
    for notify in animation.get("notifies") or []:
        where = "notify %s %s at %.3f s (frame %.2f)" % (
            notify.get("index"), notify.get("class"), notify.get("time") or 0.0,
            notify.get("frame") or 0.0)
        bullet_pick = pick is not None and str(pick["index"]).startswith(str(notify.get("index")) + ".") \
            and notify.get("class") in bullets.CLASSES \
            and abs(float(notify.get("time") or 0.0) - pick.get("time", 0.0)) <= 1e-3
        if pick is not None and not bullet_pick and (
                str(notify.get("index")) != str(pick["index"]) or notify.get("kind") != EFFECT
                or abs(float(notify.get("time") or 0.0) - pick.get("time", 0.0)) > 1e-3):
            continue                                    # an effect block: its one notify only
        if nested:
            where = "%s %s" % (effect_sources.leaf(key), where)
            if notify.get("kind") in (GHOST_KIND, VISIBILITY) or clip_states.is_weapon_notify(notify):
                ctx.report.note("effect: %s: on a prop clip, not applied" % where)
                continue
        if notify.get("kind") == GHOST_KIND:
            # The ghost's materials; its copies are not placed (spawn timing undecoded).
            from ..effects import ghost
            ghost.build(ctx, root, notify, effect_sources.leaf(key), where)
            continue
        if notify.get("class") in bullets.CLASSES:
            # The bullets it spawns: their effects and hit effects, as effect notifies.
            made, lines = bullets.notifies_for(root, key, notify, float(animation.get("frameRate") or 30.0))
            if bullet_pick:
                made = [b for b in made if str(b.get("index")) == str(pick["index"])]    # the block's one bullet
            for line in lines:
                ctx.report.note("effect: %s: %s" % (where, line))
            chosen.extend((b, "%s bullet %s" % (where, b["bullet"])) for b in made)
            if made or lines:
                continue
        if clip_states.is_weapon_notify(notify):
            weapon_notifies.append((notify, where))     # keyed on the attached weapon below
            continue
        if notify.get("kind") == VISIBILITY:
            # A blueprint component shown or hidden over the notify; its end effect and material.
            lines, effects, ends = clip_states.visibility(ctx, armature, notify, start, rate, effect_sources.leaf(key), root)
            for line in lines:
                ctx.report.note("effect: %s: %s" % (where, line))
            chosen.extend((e, where + " end") for e in effects)
            controllers.extend((package, frame, where + " end", None) for package, frame in ends)
            continue
        if notify.get("kind") == MATERIAL_CONTROLLER and notify.get("materialController"):
            # A notify state's end starts the controller's End phase.
            end = notify.get("endFrame") if notify.get("state") else None
            controllers.append((effect_sources.norm(notify["materialController"]), notify.get("frame") or 0.0, where,
                                end))
            continue
        if notify.get("kind") != EFFECT:
            kind = ("material controller %s, not applied" % effect_sources.leaf(
                notify.get("materialController") or "")
                    if notify.get("kind") == MATERIAL_CONTROLLER else "not supported")
            ctx.report.note("effect: %s: %s" % (where, kind))
            continue
        if (notify.get("ueanim") or "").lower() != body:
            ctx.report.note("effect: %s: on %s, not the imported %s" % (
                where, effect_sources.leaf(notify.get("ueanim")), effect_sources.leaf(key)))
            continue
        effect = notify.get("effect") or {}
        if pick is None and nested is None and effects_at_import.has(
                armature, effect_sources.swap(ctx, root, effect_sources.norm(effect.get("group") or "") or ""),
                effect.get("socket")):
            ctx.report.note("effect: %s: the character wears it since its import" % where)
            continue
        chosen.append((notify, where))
    from ..effects.masters import cloud_card
    chosen = cloud_card.pick_family(ctx, chosen)        # one of the PC / PCOpt cloud sets
    # Objects and collections are named by the notify's index. A montage lists its own
    # notifies and its sequences', each counted from 0, so two can share one: the second
    # placed one becomes `<index>.<n>`.
    tags, seen = {}, {}
    for notify, _where in chosen:
        index = str(notify.get("index"))
        seen[index] = seen.get(index, 0) + 1
        tags[id(notify)] = index if seen[index] == 1 else "%s.%d" % (index, seen[index] - 1)

    # The plan: groups, their material instances, the templates.
    groups = {}
    for notify, _where in chosen:
        group = effect_sources.norm(notify["effect"].get("group") or "")
        if group not in groups:
            groups[group] = effect_sources.resolve_group(root, group) if group else None
        for entry in groups[group] or []:
            for mi in effect_sources.step_materials(ctx, root, entry):
                if mi not in ctx.placer.materials:
                    ctx.placer.materials[mi] = effect_sources.material_info(root, mi, ctx.report)
    for name in sorted({i.template for i in ctx.placer.materials.values() if i.template}):
        ctx.placer.templates[name] = heart.append_material(
            ctx, name, effect_sources.CATEGORY, "the notify meshes that need it keep their imported "
                                        "materials")

    suffix = placer.suffix_of(ctx)
    if pick is not None:
        home = placer.collection(pick["home"], pick["label"] + suffix)
    elif nested:
        home = placer.collection(nested["home"], nested["label"] + suffix)
    else:
        home = action_collection(ctx.scene, armature, ctx.character, effect_sources.leaf(key), True)
        from ..importer import finish
        tag = finish.colour_of(armature)
        finish.paint(next((c for c in bpy.data.collections if home.name in c.children), None), tag)
        ctx.report.note("effect: into %s" % "/".join((placer.EFFECTS, home.name)))
    from ..core import scene_state, steps
    if steps.stepping() and getattr(ctx, "hidden_home", None) is None:
        ctx.hidden_home = scene_state.Hidden(ctx.scene, home)   # out of view until the effects are complete
    anim_name = nested["anim"] if nested else effect_sources.leaf(key)
    props_played = []   # (placed prop armature, its objects, its DataAsset item, on frame): their clips' notifies later
    used_names = set()
    placed = []
    loose = []      # not attached: (notify, the objects hung on the armature)
    timed = []      # visibility keys: (objects, on, off)
    takeovers = []  # (frame, where): an instance of the character stays from here, the main character goes
    spawners = []   # GN_ParticleSpawn: (spawner, notify, step), baked after the rest pose
    lights = []     # EffectModelLight DataAssets: (notify, entry, where), built once the clip's receivers are placed

    world_tops = []     # world-space particles of attached notifies: (their top object, spawn frame)
    ctx.after_pose = []     # reads of the posed socket over the clip (world-space ribbons), run once the pose is back
    pose = armature.data.pose_position
    armature.data.pose_position = "REST"    # sockets are read in the rest pose
    bpy.context.view_layer.update()
    try:
        for number, (notify, where) in enumerate(chosen):
            yield "effect %d/%d" % (number + 1, len(chosen)), 0.9 * number / max(1, len(chosen))
            effect = notify["effect"]
            group = effect_sources.norm(effect.get("group") or "")
            entries = groups.get(group)
            if pick is not None and entries:
                index = int(pick.get("entry") or 0)
                entries = entries[index:index + 1]       # one system of the group
            if entries is None:
                ctx.report.note("effect: %s: nothing to place, %s is not in the export"
                                % (where, effect_sources.leaf(group)))
                continue
            socket = pick["socket"] if pick is not None and pick.get("socket") else effect.get("socket")
            socket = None if socket in placer.NO_BONE else socket
            bone = ue_space.find_bone(armature, socket) if socket else None
            frame = ue_space.ue_bone_frame(armature, socket) if socket else Matrix.Identity(4)
            if socket and (bone is None or frame is None):
                ctx.report.note("effect: %s: skipped, the body has no socket %s" % (where, socket))
                continue
            # A socket right under Root (Lupa's WeaponProp07): its mesh DataAssets follow its
            # location only; a hand socket keeps its frame (Daniya's staff).
            under_root = bone is not None and bone.parent is not None \
                and naming.strip_suffix(bone.parent.name).lower() == placer.ROOT_BONE.lower()
            bone = bone.name if bone is not None else None    # imports below rebuild bones
            local = pick["local"] if pick is not None and pick.get("local") is not None else \
                ue_space.ue_local(effect.get("location"), effect.get("rotation"),
                                    effect.get("scale"))
            notes = []
            planned = placer.plan_steps(ctx, entries, local, notes, ages=True)
            offsets = placer.sort_offsets([p for p in planned if not p["particle"]
                                           or p["particle"]["placed"]],
                                          ctx, where)
            tag = tags[id(notify)]
            label = "notify %s (%s)" % (tag, effect_sources.leaf(group))
            for entry in entries:
                if entry.get("fog"):
                    notes.append(timed_fog(ctx, ctx.armature if nested else armature, notify, entry, anim_name, tag, start, rate))
                if entry.get("light"):
                    lights.append((notify, entry, where))
                    notes.append("point light %s (built with the effects it lights)" % entry["light"]["name"])
            target, attached, count, spans = None, [], 0, []
            own = []        # (timed index, off) of this notify's own-model parts
            for step in planned:
                item, plan = step["item"], step["particle"]
                if plan is not None and not plan["placed"]:
                    placer.renderer_line(ctx, label, item, plan, step["inputs"], [])
                    continue
                from ..effects.masters import base_ref
                step["spawn_offset"] = base_ref.spawn_offset(ctx, step)
                on, off, why = window(notify, step, start, rate)
                if target is None:
                    target = placer.collection(home, child_name(notify, group, suffix,
                                                                used_names))
                lifetime = plan["lifetime"] if plan else None
                keyed = ((lambda age, on=on, lifetime=lifetime: on + age * lifetime * rate)
                         if lifetime else None)
                # A mesh DataAsset on a Root socket follows its location only.
                step["location_only"] = plan is None and under_root \
                    and effect.get("attachToSocket") is not False
                step["spawn_frame"] = on        # a decal ages from here
                # The clip's clock for a DataAsset curve keyed on the object: when it starts, when it is stopped.
                step["notify_frames"] = {"on": on, "stop": stop_frame(notify, start), "rate": rate,
                                         "last": frames[1]}
                if step.get("spawner"):         # GN_ParticleSpawn: the emitter's spawner, baked below
                    from ..effects import particle_spawn
                    built = particle_spawn.build(ctx, step, target, OBJECT_PREFIX + tag, suffix)
                    if built is None:
                        notes.append("%s: no spawner (reported)" % step["spawner"]["emitter"])
                        continue
                    spawners.append((built[0], notify, step))
                else:
                    built = placer.build_step(ctx, step, armature, bone, frame, target,
                                              OBJECT_PREFIX + tag, suffix,
                                              offsets.get(id(step), 0.0), keyed)
                if built is None:
                    notes.append("%s.uemodel is not in the export" % effect_sources.leaf(item["mesh"]))
                    continue
                top, meshes, objects = built
                if plan is None:
                    # Its own clip from the notify's on frame; its notifies once the clip is placed (follow_clips).
                    prop = next((o for o in objects if o.type == "ARMATURE"), None)
                    if placer.own_animation(ctx, prop, item, on) is not None and not nested:
                        props_played.append((prop, objects, item, on))
                for obj in objects:
                    obj["ww_notify"] = tag
                    obj["ww_group"] = group
                    obj["ww_socket"] = socket or ""
                    obj["ww_anim"] = key
                    obj["ww_delay"] = step["delay"]
                if plan is not None and not step.get("spawner"):     # a GN_ParticleSpawn spawner has its own line
                    placer.renderer_line(ctx, label, item, plan, step["inputs"],
                                         sorted(step["inputs"][0]) if step["inputs"]
                                         and step["inputs"][0] else [])
                if not step.get("spawner"):     # a GN_ParticleSpawn spawner has no parent; keyed when baked
                    attached.append(top)
                    if plan is not None and plan.get("local_space") is False and plan.get("kind") != "ribbon"                             and effect.get("attachToSocket") is not False:
                        # A world-space particle leaves the socket where it spawns (frozen below, in the pose).
                        world_tops.append((top, on))
                    copy = next((o for o in objects if o.type == "ARMATURE"), None)
                    # Only for a placed armature copy: walking every object of the file per step cost minutes on a
                    # big clip (Aimisi Attack04, 492 steps x ~2,800 objects).
                    extras = [o for o in bpy.data.objects
                              if o.get(related_module().INSTANCE_PROPERTY) == copy] if copy is not None else []
                    for obj in extras:          # the instance's head empties, removed with the clip
                        obj["ww_anim"] = key
                    timed.append((objects + extras, on, off))
                    if plan is None and own_model(armature, item):
                        own.append((len(timed) - 1, off))
                spans.append("%s on %.2f, %s" % (effect_sources.leaf(item["mesh"]), on,
                                                 ("off %.2f (%s)" % (off, why)) if off is not None
                                                 else why))
                placed.extend(objects)
                count += len(meshes)
            if len(own) >= 2:
                # A notify that places a whole instance of the character (two or more parts of its own model, as in
                # Daniya's AM_Burst01: Body01 = _Body + _Up2) is what remains after the clip: it stays, and the main
                # character's own meshes are hidden from its end (Body01a, one part, ends as any effect).
                ends = [o for _i, o in own if o is not None]
                for index, _off in own:
                    objects_, on_, _o = timed[index]
                    timed[index] = (objects_, on_, None)
                if ends:
                    takeovers.append((max(ends), where))
            if effect.get("attachToSocket") is False:
                loose.append((notify, attached))
            status = ("nothing to place" if not count else
                      "%d mesh(es) %s" % (count, "on socket %s" % socket
                                          if effect.get("attachToSocket") is not False and socket
                                          else "at the socket's world transform"
                                          if effect.get("attachToSocket") is False
                                          else "at the armature's origin"))
            extra = []
            if effect.get("conditional"):
                extra.append("plays only with gameplay tags")
            if effect.get("locationType") not in (None, 0):
                extra.append("locationType %s placed as a socket" % effect["locationType"])
            ctx.report.note("effect: %s: %s%s%s%s" % (
                where, effect_sources.leaf(group) + ", ", status,
                ("; " + "; ".join(spans)) if spans else "",
                ("; " + "; ".join(sorted(set(notes + extra)))) if notes or extra else ""))
            if target is not None and not count and not target.objects:
                bpy.data.collections.remove(target)
    finally:
        armature.data.pose_position = pose
        bpy.context.view_layer.update()

    # Not attached: where the socket was on the notify's frame, then left there (from the baked pose, not a scene
    # evaluation per notify: ~25 s on Aimisi's AM_Attack04).
    scene = ctx.scene
    current = (scene.frame_current, scene.frame_subframe)
    # A state's play-on-end effect spawns at the state's end (`window`), so it is left where the socket is then.
    freeze_world_tops(scene, [(top, start + (notify["endFrame"] if notify.get("state")
                                             and notify["effect"].get("playOnEnd") else notify["frame"]))
                              for notify, tops in loose for top in tops])
    # In the pose now: the world-space ribbons' socket reads, then each world-space particle of an attached notify
    # left where the socket was on its spawn frame (the game simulates it in world space from there).
    later, ctx.after_pose = ctx.after_pose, None
    for fill in later:
        fill()
    evaluated = freeze_world_tops(scene, world_tops)
    if world_tops:
        ctx.report.note("effect: %d world-space particle(s) of attached notifies left at the socket's transform on "
                        "their spawn frames (%d scene evaluation(s))" % (len(world_tops), evaluated))
    scene.frame_set(current[0], subframe=current[1])

    if lights:                      # the clip's point lights, on the objects they light
        from ..effects import effect_light
        receivers = effect_light.receivers_of(placed)
        for notify, entry, where in lights:
            if not receivers:
                ctx.report.note("effect: [effect_light_no_receiver] %s: %s not built: the clip places nothing "
                                "whose master takes the effect's lights" % (where, entry["light"]["name"]))
                continue
            on, off, _why = window(notify, {"delay": entry.get("delay") or 0.0, "particle": None,
                                            "asset_life": None}, start, rate)
            group = effect_sources.norm(notify["effect"].get("group") or "")
            target = placer.collection(home, child_name(notify, group, suffix, used_names))
            obj = effect_light.build(ctx, armature, entry["light"], target, on, stop_frame(notify, start), rate,
                                     receivers, last=frames[1])
            obj["ww_notify"] = tags[id(notify)]
            obj["ww_group"] = group
            obj["ww_anim"] = key
            placed.append(obj)
            timed.append(([obj], on, off))
    if spawners:                    # GN_ParticleSpawn: the anchor paths, in the clip's pose
        from ..effects import particle_spawn
        reading, poses = particle_spawn.read_poses_steps(scene, armature, spawners, start, rate, frames[1]), None
        while poses is None:
            try:
                yield "following the character, frame %d/%d" % next(reading), 0.9
            except StopIteration as finished:
                poses = finished.value
        for number, (spawner, notify, step) in enumerate(spawners):
            if number % 10 == 0:
                yield "particle path %d/%d" % (number + 1, len(spawners)), 0.9
            line = particle_spawn.bake(ctx, spawner, armature, notify, step, start, rate, frames[1], poses)
            if line:
                ctx.report.note("effect: spawner " + line)
    for objects, on, off in timed:
        key_visibility(objects, start, on, off)
    as_blocks = getattr(ctx, "as_blocks", False) and not nested and pick is None
    for package, frame, where, end in controllers:
        if as_blocks:
            # The clip's material controllers on the character as state blocks on the notify's window.
            from . import state_blocks
            lines = []
            stop = start + float(end) if end is not None and float(end) > frame else None
            state_blocks.from_clip(armature, package, start + frame, stop, anim_name, lines,
                                   extra={"clip": anim_name})
            for line in lines:
                ctx.report.note("effect: %s: %s" % (where, line))
            continue
        # The clip's material controllers, keyed on the character's materials (a prop clip: the prop's).
        for line in clip_states.controller(ctx, armature, package, frame, start, rate, anim_name, root,
                                           end_frame=end, target=nested):
            ctx.report.note("effect: %s: %s" % (where, line))
    if not nested and pick is None:
        # The prop clips this clip starts: effect props' own clips, then the components' follow maps (follow_clips).
        from . import follow_clips
        for prop, objects, item, on in props_played:
            meshes = [o for o in objects if o.type == "MESH"]
            placed += follow_clips.nested(ctx, prop, meshes, item.get("mesh"), effect_sources.norm(item["animation"]),
                                          on, data, home, anim_name, place, None,
                                          "effect prop %s" % effect_sources.leaf(item.get("mesh") or ""))
        placed += follow_clips.run(ctx, armature, data, animation, key, start, rate, home, place)
    for where, line in clip_states.weapon(armature, weapon_notifies, start, rate, effect_sources.leaf(key)):
        ctx.report.note("effect: %s: %s" % (where, line))
    if takeovers:
        frame_at, where = min(takeovers)
        mains = main_meshes(armature)
        key_visibility(mains, start, start, frame_at)
        for obj in mains:
            obj[TAKEOVER_PROPERTY] = key
        ctx.report.note("effect: %s: the instance it places stays after frame %.2f; %d mesh(es) of %s hidden from "
                        "there"
                        % (where, frame_at, len(mains), armature.name))
    scene.frame_set(current[0], subframe=current[1])
    return placed


def bone_parent(top):
    """(armature, bone name) the top hangs from through static parents, or (None, None)."""
    obj = top
    while obj is not None and obj.parent is not None:
        if obj.parent.type == "ARMATURE" and obj.parent_type == "BONE":
            return obj.parent, obj.parent_bone
        obj = obj.parent
    return None, None


def pose_from_action(armature, bone_name, frame):
    """The bone's pose matrix (armature space) at `frame`, from the armature's active action alone (the baked clip:
    every pose channel keyed), parents first; None when a channel or the action is missing or NLA drives it."""
    from bpy_extras import anim_utils
    from mathutils import Euler, Quaternion, Vector
    data = armature.animation_data
    if data is None or data.action is None or len(data.nla_tracks):
        return None
    bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)
    if bag is None:
        return None
    chain, bone = [], armature.pose.bones.get(bone_name)
    while bone is not None:
        chain.append(bone)
        bone = bone.parent
    matrix = Matrix.Identity(4)
    for pose in reversed(chain):
        if pose.constraints:
            return None

        def channel(prop, count, default, pose=pose):
            values = []
            for i in range(count):
                curve = bag.fcurves.find('pose.bones["%s"].%s' % (pose.name, prop), index=i)
                values.append(curve.evaluate(frame) if curve is not None else default[i])
            return values
        location = Vector(channel("location", 3, (0.0, 0.0, 0.0)))
        scale = Vector(channel("scale", 3, (1.0, 1.0, 1.0)))
        if pose.rotation_mode == "QUATERNION":
            rotation = Quaternion(channel("rotation_quaternion", 4, (1.0, 0.0, 0.0, 0.0))).normalized()
        else:
            rotation = Euler(channel("rotation_euler", 3, (0.0, 0.0, 0.0)), pose.rotation_mode).to_quaternion()
        rest = pose.bone.matrix_local if pose.parent is None else \
            pose.parent.bone.matrix_local.inverted() @ pose.bone.matrix_local
        matrix = matrix @ rest @ Matrix.LocRotScale(location, rotation, scale)
    return matrix


_proved = set()     # (armature, bone, action) pointers whose baked-pose prediction matched a real frame_set


def proof_key(armature, bone):
    data = armature.animation_data
    action = data.action if data is not None else None
    return (armature.as_pointer(), bone, action.as_pointer() if action is not None else 0)


ISOLATED_SCENE = "WW_Evaluate"     # the scene `Isolated` evaluates a few objects in, removed afterwards


class Isolated:
    """A few objects evaluated at a frame without the rest of the file: a scene of their own holding them, their
    parents and every constraint target they reach. Stepping the user's scene to a frame evaluates every object in it
    (seconds on a scene with a few thousand effect objects); this evaluates only what the matrices depend on. `ok` is
    False when one of them is driven (a driver can read anything), and the caller steps the scene as before."""

    def __init__(self, scene, objects):
        self.scene, self.temp, self.ok = scene, None, True
        needed, todo = {}, list(objects)
        while todo:
            obj = todo.pop()
            if obj is None or obj.as_pointer() in needed:
                continue
            needed[obj.as_pointer()] = obj
            data = obj.animation_data
            if data is not None and len(data.drivers):
                self.ok = False
                return
            todo.append(obj.parent)
            todo += self.targets(obj.constraints)
            if obj.type == "ARMATURE" and obj.pose is not None:
                for bone in obj.pose.bones:
                    todo += self.targets(bone.constraints)
        if not needed:
            self.ok = False
            return
        self.temp = bpy.data.scenes.new(ISOLATED_SCENE)
        self.temp.render.fps, self.temp.render.fps_base = scene.render.fps, scene.render.fps_base
        for obj in needed.values():
            self.temp.collection.objects.link(obj)

    @staticmethod
    def targets(constraints):
        found = []
        for constraint in constraints:
            found.append(getattr(constraint, "target", None))
            for item in getattr(constraint, "targets", None) or []:
                found.append(getattr(item, "target", None))
        return [t for t in found if t is not None]

    def world_at(self, frame, objects):
        """{object: its world matrix at `frame`} for `objects` (all among the ones given at the start)."""
        self.temp.frame_set(int(math.floor(frame)), subframe=frame - math.floor(frame))
        depsgraph = self.temp.view_layers[0].depsgraph
        return {obj: obj.evaluated_get(depsgraph).matrix_world.copy() for obj in objects}

    def close(self):
        if self.temp is not None:
            bpy.data.scenes.remove(self.temp)
            self.temp = None


def world_matrices_at(scene, obj, frames):
    """{frame: obj's world matrix at that frame} without a scene evaluation per frame when `obj` hangs from a bone of
    an armature whose active action alone drives it (`pose_from_action`); the first frame is checked against a real
    frame_set, and any difference over 1e-4 (or no such bone) takes one frame_set per frame. The scene is put back on
    its frame."""
    frames = sorted(set(frames))
    if not frames:
        return {}
    now = scene.frame_current + scene.frame_subframe
    armature, bone = bone_parent(obj)
    here = pose_from_action(armature, bone, now) if armature is not None else None
    found = {}
    if here is not None:
        arm, world_now = armature.matrix_world.copy(), obj.matrix_world.copy()

        def predicted(frame):
            then = pose_from_action(armature, bone, frame)
            return arm @ then @ here.inverted() @ arm.inverted() @ world_now if then is not None else None
        key = proof_key(armature, bone)
        if key in _proved:                              # checked earlier: no scene evaluation at all
            found = {frame: predicted(frame) for frame in frames}
            if all(m is not None for m in found.values()):
                return found
            found = {}
    isolated = Isolated(scene, [obj])
    try:
        if here is not None:
            first = frames[0]
            want = isolated.world_at(first, [obj])[obj] if isolated.ok else None
            if want is None:
                scene.frame_set(int(math.floor(first)), subframe=first - math.floor(first))
                want = obj.matrix_world.copy()
            got = predicted(first)
            if got is not None and max(abs(a - b) for ra, rb in zip(want, got) for a, b in zip(ra, rb)) <= 1e-4:
                found = {frame: predicted(frame) for frame in frames}
                _proved.add(key)
        if not found:
            for frame in frames:
                if isolated.ok:
                    found[frame] = isolated.world_at(frame, [obj])[obj]
                else:
                    scene.frame_set(int(math.floor(frame)), subframe=frame - math.floor(frame))
                    found[frame] = obj.matrix_world.copy()
    finally:
        isolated.close()
    if not isolated.ok:
        scene.frame_set(int(math.floor(now)), subframe=now - math.floor(now))
    return found


def freeze_world_tops(scene, world_tops):
    """Each world-space particle top left at its parent socket's transform on its spawn frame, unparented.

    One scene evaluation per particle cost ~190 s on Aimisi's Attack04 (a frame_set evaluates every object of the
    file). So the socket's pose at each spawn frame comes from the baked clip's F-curves (`pose_from_action`); the
    top's world matrix at that frame = armature @ pose(t) @ pose(now)^-1 @ armature^-1 @ its world matrix now (its own
    transform under the socket is static). The first three frames are checked against a real frame_set; any
    difference over 1e-4, or a top whose armature is driven by NLA (a prop clip), takes the exact per-frame route.
    Returns the number of scene evaluations."""
    if not world_tops:
        return 0
    now = scene.frame_current + scene.frame_subframe
    plans, slow = [], []
    for top, when in world_tops:
        armature, bone = bone_parent(top)
        here = pose_from_action(armature, bone, now) if armature is not None else None
        if armature is None or here is None:
            slow.append((top, when))
            continue
        plans.append((top, when, armature, bone, top.matrix_world.copy(), here))

    def predicted(plan):
        top, when, armature, bone, world_now, here = plan
        then = pose_from_action(armature, bone, when)
        if then is None:
            return None
        arm = armature.matrix_world
        return arm @ then @ here.inverted() @ arm.inverted() @ world_now
    # Checked against a real evaluation: the first three frames of the (armature, bone, action) pairs not proved yet.
    unproved = [p for p in plans if proof_key(p[2], p[3]) not in _proved]
    checked = sorted({round(p[1], 4) for p in unproved})[:3]
    isolated = Isolated(scene, [p[0] for p in unproved] + [t for t, _w in slow])
    try:
        return _check_and_place(scene, isolated, plans, unproved, checked, slow, predicted)
    finally:
        isolated.close()


def _check_and_place(scene, isolated, plans, unproved, checked, slow, predicted):
    """`freeze_world_tops`' checks and its exact per-frame route, read in `isolated` when it can, else by stepping the
    scene (and putting it back). Returns the number of evaluations."""
    now = scene.frame_current + scene.frame_subframe
    evaluations = 0
    for when in checked:
        group = [p for p in unproved if round(p[1], 4) == when]
        if isolated.ok:
            matrices = isolated.world_at(when, [p[0] for p in group])
        else:
            scene.frame_set(int(math.floor(when)), subframe=when - math.floor(when))
            matrices = {p[0]: p[0].matrix_world.copy() for p in group}
        evaluations += 1
        for plan in group:
            want, got = matrices[plan[0]], predicted(plan)
            if got is None or max(abs(a - b) for ra, rb in zip(want, got) for a, b in zip(ra, rb)) > 1e-4:
                slow.extend((p[0], p[1]) for p in plans)
                plans = []
                break
        if not plans:
            break
    if plans and checked:
        _proved.update(proof_key(p[2], p[3]) for p in plans if round(p[1], 4) in checked)
    if evaluations and not isolated.ok:
        scene.frame_set(int(math.floor(now)), subframe=now - math.floor(now))
    results = [(plan[0], predicted(plan)) for plan in plans]
    by_frame = {}
    for top, when in slow:
        by_frame.setdefault(round(when, 4), []).append(top)
    for when in sorted(by_frame):
        if isolated.ok:
            results += list(isolated.world_at(when, by_frame[when]).items())
        else:
            scene.frame_set(int(math.floor(when)), subframe=when - math.floor(when))
            results += [(top, top.matrix_world.copy()) for top in by_frame[when]]
        evaluations += 1
    if by_frame and not isolated.ok:
        scene.frame_set(int(math.floor(now)), subframe=now - math.floor(now))
    for top, matrix in results:
        top.parent = None
        top.matrix_world = matrix
    return evaluations


def share_materials(ctx, placed):
    """Own material copies that differ only in their particle values become one material per shape, the values on the
    objects (`material_share`): each copy costs memory in every depsgraph that holds its object."""
    from ..effects import material_share
    before, after, curves = material_share.share(placed)
    if before != after:
        ctx.report.note("effect: %d own material copies shared as %d material(s), their particle values on the objects "
                        "(%d input curve(s) moved to object attributes)" % (before, after, curves))


def write_section(ctx, anim):
    """Write this animation's section in the character's report text, replacing an earlier
    one."""
    name = report_module.text_name(ctx.character)
    text = bpy.data.texts.get(name) or bpy.data.texts.new(name)
    body = text.as_string()
    marker = SECTION % anim
    if marker in body:
        head, _, rest = body.partition(marker)
        nxt = rest.find("\n== Notifies: ")
        body = head.rstrip("\n") + ("\n" + rest[nxt + 1:] if nxt >= 0 else "")
    lines = [marker]
    for category, message in ctx.report.warnings:
        lines.append("  [%s] %s" % (category, message))
    lines.extend("  " + n for n in ctx.report.notes)
    text.clear()
    text.write(body.rstrip("\n") + ("\n\n" if body.strip() else "") + "\n".join(lines) + "\n")
    text.use_fake_user = True
    return text


# ---------------------------------------------------------------------- the UI

def blueprint_of(armature, character):
    """`BP_Lupa` when the placer saw the character's blueprint, else the character's name."""
    return armature.get(effect_sources.BLUEPRINT_PROPERTY) or character


def action_collection(scene, armature, character, anim, create):
    """The collection `Effects/<BP>_Anim/<anim>` (the multi-character `_2` on `<BP>_Anim`); made and
    emptied when `create`, else found or None. Another animation's collection is never
    touched."""
    suffix = placer.suffix_of(SimpleNamespace(character=character))
    name = blueprint_of(armature, character) + ANIM_SUFFIX + suffix
    effects = next((c for c in scene.collection.children if naming.same(c.name, placer.EFFECTS)),
                   None)
    if not create:
        anims = placer.child(effects, name) if effects else None
        return placer.child(anims, anim) if anims else None
    effects = placer.effects_collection(scene)
    anims = placer.collection(effects, name, empty=False)
    return placer.collection(anims, anim)


def child_name(notify, group, suffix, used):
    """`<frame>_<group short name>`: the file's `shortName` when it has one (taken from the
    data, never invented), else the group's own name. Two notifies on one
    frame with one group get `_2`, `_3`."""
    short = (notify.get("effect") or {}).get("shortName") or effect_sources.leaf(group)
    base = "%d_%s" % (int(round(notify.get("frame") or 0.0)), short)
    name, n = base, 1
    while name in used:
        n += 1
        name = "%s_%d" % (base, n)
    used.add(name)
    return name + suffix


def remove(scene, armature, anim):
    """Remove animation effects: the action's collection, its objects, their keys and
    the material copies nothing else uses. The clip stays. Returns how many placed objects
    were removed."""
    character = multi.character_of(armature) or naming.strip_suffix(armature.name)
    clip_states.remove(armature, anim)                   # visibility and controller keys, with or without effects
    from . import effect_blocks, recipes, state_blocks
    effect_blocks.drop_clip(armature, anim)              # the clip's blocks: registry rows and markers
    lines = []
    for block_id in [b for b, e in state_blocks.registry(armature).items() if e.get("clip") == anim]:
        state_blocks.remove(armature, block_id, lines)   # the controllers the clip played, as blocks
    recipes.forget_clip(armature, anim)
    found = action_collection(scene, armature, character, anim, False)
    if found is None:
        return 0
    from ..effects.masters import distortion_mp
    from ..effects import effect_fog, ghost
    ghost.remove(armature, anim)                         # the clip's ghost materials
    effect_fog.drop(scene, lambda r: r["key"].startswith(fog_prefix(armature, anim)))
    count = len([o for o in found.all_objects if o.get(placer.PLACED)]) + len(
        [o for c in [found] + list(found.children_recursive)
         for o in distortion_mp.placed_for(c)])
    placer.clear(found)
    for obj in [o for o in bpy.data.objects if o.get(TAKEOVER_PROPERTY)
                and effect_sources.leaf(o[TAKEOVER_PROPERTY]) == anim]:
        clear_visibility_keys(obj)                    # the main character, shown again
        del obj[TAKEOVER_PROPERTY]
    for obj in [o for o in bpy.data.objects if o.get(placer.PLACED) and o.get("ww_anim")
                and effect_sources.leaf(o["ww_anim"]) == anim and o.get(related_module().INSTANCE_PROPERTY) is not None]:
        homes = list(obj.users_collection)
        bpy.data.objects.remove(obj, do_unlink=True)
        for home in homes:
            if home.get(placer.PLACED) and not home.all_objects:
                for parent in [c for c in bpy.data.collections if home.name in c.children]:
                    parent.children.unlink(home)
                bpy.data.collections.remove(home)
    parents = [c for c in bpy.data.collections if found.name in c.children]
    bpy.data.collections.remove(found)
    for parent in parents:
        if not parent.children and not parent.objects and parent.get(placer.PLACED):
            bpy.data.collections.remove(parent)
    for material in [m for m in bpy.data.materials if m.get(effect_materials.MI_PROPERTY)]:
        if material.users == 0:
            bpy.data.materials.remove(material)
    return count


def clear_visibility_keys(obj):
    data = obj.animation_data
    if data is not None and data.action is not None:
        from bpy_extras import anim_utils
        bag = anim_utils.action_get_channelbag_for_slot(data.action, data.action_slot)
        for curve in [c for c in (bag.fcurves if bag is not None else []) if c.data_path in ("hide_viewport", "hide_render")]:
            bag.fcurves.remove(curve)
    obj.hide_viewport = obj.hide_render = False


REMOVED_CLIP = "ww_removed_clip"    # on the armature: the clip Remove Animation took off, whose effects may stay


def clip_stem(armature):
    """The clip whose effects Remove Clip Effects removes: the imported one, else the one Remove Animation took off.
    None when there is neither."""
    action = baked_action(armature)
    if action is not None:
        return Path(action[_anim_path_key()]).stem
    return armature.get(REMOVED_CLIP) if armature is not None else None


def baked_action(armature):
    """The armature's action from Import Animation, with its .ueanim path, or None."""
    from . import anim_import
    data = armature.animation_data if armature is not None else None
    action = data.action if data is not None else None
    return action if action is not None and action.get(anim_import.ANIM_PATH) else None


def listed(anim_path):
    """Is the clip in its folder's `WW_Notifies.json`? (Read once per file version.)"""
    root = paths.find_export_root(anim_path)
    if root is None:
        return False
    key = package_of(root, anim_path) or ""
    files = [p for p in (export_layout.notifies_folder_file(root, key),) if p is not None and p.is_file()]
    return any(_listed(str(p), p.stat().st_mtime, key) for p in files)


@functools.lru_cache(maxsize=16)
def _listed(path, _mtime, key):
    data, _note = parse(path)
    return data is not None and animation_of(data, key) is not None


HINT_OBJECTS = 500          # placed objects from which Import Effects suggests saving and reopening before a render


class WW_OT_import_animation_effects(_Stepped, bpy.types.Operator):
    """Place the effects and material changes of the selected character's imported animation as the game plays them, as blocks: one per effect, one per material change, each retimed in the NLA editor or removed on its own"""

    bl_idname = "ww.import_animation_effects"
    bl_label = "Import Effects"
    bl_options = {"UNDO"}           # no Adjust Last Operation: it would run the whole import again at once

    @classmethod
    def poll(cls, context):
        from ..states import state_list
        action = baked_action(state_list.chosen(context))
        if action is None:
            cls.poll_message_set("The selected character has no imported animation")
            return False
        if not listed(action[_anim_path_key()]):
            cls.poll_message_set("No notifies file (WW_Notifies.json beside the clip, or notifies.json) lists this animation")
            return False
        return True

    def invoke(self, context, event):
        if context.window is None or bpy.app.background:
            return self.execute(context)
        # In steps: Blender stays drawn, the status bar shows the progress and a Cancel button.
        from ..states import state_list
        action = baked_action(state_list.chosen(context))
        return self.start(context, self.steps(context), "Importing the effects of %s" % naming.strip_suffix(action.name))

    def execute(self, context):
        from ..states import state_list
        from ..core import steps
        from ..ui import ops_setup
        progress = None
        if context.window is not None:
            action = baked_action(state_list.chosen(context))
            progress = ops_setup.Progress(context, "the effects of %s" % naming.strip_suffix(action.name))
        try:
            return steps.run_through(self.steps(context), progress)
        finally:
            if progress is not None:
                progress.end()

    def steps(self, context):
        """The import as a job (`core/steps.py`)."""
        from ..states import state_list
        from . import anim_import
        from ..core import timing
        from ..ui import ops_setup
        armature = state_list.chosen(context)
        action = baked_action(armature)
        frames = tuple(action.get(anim_import.FRAMES) or action.frame_range)
        timing.begin("Import Effects %s" % naming.strip_suffix(action.name))
        placed = yield from run_steps(armature, str(prefs.relocated(action[anim_import.ANIM_PATH])),
                                      (int(frames[0]), int(frames[1])), as_blocks=True)
        timing.end("%d object(s) placed, %d objects in the file" % (len(placed), len(bpy.data.objects)))
        # Blender keeps the memory an import used until the file is opened again (several GB after a large clip),
        # and the render and the Rendered viewport then run slower in this session.
        hint = "; save and reopen the file before rendering, which frees the memory this import held"             if len(placed) >= HINT_OBJECTS else ""
        line = "%d effect object(s) placed for %s" % (len(placed), naming.strip_suffix(action.name))
        name = report_module.text_name(multi.character_of(armature))
        ops_setup.status_record(armature, "Effects", line + hint,
                                text=name if name in bpy.data.texts else None)
        self.report({"INFO"}, "%s -- see %s%s" % (line, name, hint))
        return {"FINISHED"}


class WW_OT_remove_animation_effects(bpy.types.Operator):
    """Remove the effects placed for the selected armature's imported animation: their objects, keys and unused material copies. The clip stays"""

    bl_idname = "ww.remove_animation_effects"
    bl_label = "Remove Clip Effects"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        from ..states import state_list
        armature = state_list.chosen(context)
        stem = clip_stem(armature)
        if stem is None:
            cls.poll_message_set("The selected character has no imported animation")
            return False
        character = multi.character_of(armature) or naming.strip_suffix(armature.name)
        if action_collection(context.scene, armature, character, stem, False) is None:
            cls.poll_message_set("No effects placed for %s" % stem)
            return False
        return True

    def invoke(self, context, event):
        from ..states import state_list
        armature = state_list.chosen(context)
        stem = clip_stem(armature)
        return context.window_manager.invoke_confirm(
            self, event, title="Remove Effects",
            message="This removes the effects placed for %s: their objects, keys and unused material copies. The "
                    "clip stays." % stem, confirm_text="Remove", icon="WARNING")

    def execute(self, context):
        from ..states import state_list
        armature = state_list.chosen(context)
        stem = clip_stem(armature)
        count = remove(context.scene, armature, stem)
        if baked_action(armature) is None and REMOVED_CLIP in armature:
            del armature[REMOVED_CLIP]
        # What the removed effects alone used (meshes, material copies, images, actions, groups without a fake
        # user) would otherwise stay until the file is saved and reopened; the importer purges the same way.
        try:
            purged = bpy.data.orphans_purge(do_local_ids=True, do_linked_ids=True, do_recursive=True)
        except (AttributeError, TypeError):
            purged = 0
        self.report({"INFO"}, "%d effect object(s) removed, %d unused datablock(s) purged" % (count, purged))
        return {"FINISHED"}


def _anim_path_key():
    from . import anim_import
    return anim_import.ANIM_PATH


CLASSES = (WW_OT_import_animation_effects, WW_OT_remove_animation_effects)
