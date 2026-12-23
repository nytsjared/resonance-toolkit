"""What the bike's Niagara effects share: one collection per bike under `Effects`, a part of it per kind (the
blueprint glow, the frame's default effects), placing a list of cues with the effect placer, and showing or hiding
placed objects.

The bike's collection is its `ww_cue_home`, so Remove Character finds it and removes it with the bike. Each kind's
part is a child collection whose name the bike records (`ww_bike_effects_<kind>`).
"""

from pathlib import Path

import bpy

HOME_SUFFIX = "_Effects"
PART = "ww_bike_effects_"               # on the bike, + kind: the name of that kind's collection
CARRIER = "Mesh"                        # a cue's component that means the bike itself


def effects_root(scene):
    from ..effects import placer
    return next((c for c in scene.collection.children if c.name == placer.EFFECTS), None)


def part(bike, scene, kind):
    """The bike's collection for `kind`, or None."""
    top = effects_root(scene)
    name = bike.get(PART + kind)
    if top is None or not name:
        return None
    return next((c for c in top.children_recursive if c.name == name), None)


def objects(bike, scene, kind):
    found = part(bike, scene, kind)
    return list(found.all_objects) if found is not None else []


def set_visible(objects_, scene, shown):
    """Show or hide placed objects in the viewport and the render (the placer leaves a cue's objects disabled)."""
    from ..effects import placer
    for obj in objects_:
        if obj.get(placer.STATE_DISABLED):
            obj.hide_viewport = not shown
        obj.hide_render = not shown
        for layer in scene.view_layers:
            try:
                obj.hide_set(not shown, view_layer=layer)
            except RuntimeError:
                pass        # the object's collection is excluded from that layer


def context(bike, root, shader_blend, compendium_blend, blueprint):
    """The placer's context for effects on this bike."""
    from ..animation import notifies
    from ..effects import effect_sources
    ctx = notifies.context_for(bike, Path(root), shader_blend, compendium_blend)
    ctx.placer.blueprint = effect_sources.leaf(effect_sources.norm(blueprint or ""))
    return ctx


def new_part(ctx, bike, kind, label):
    """An empty collection for `kind` inside the bike's own, both made when missing."""
    from ..effects import effect_sources, placer
    from ..importer import finish
    suffix = placer.suffix_of(ctx)
    name = bike.name + HOME_SUFFIX + suffix
    bike[effect_sources.CUE_HOME_PROPERTY] = name
    home = placer.collection(placer.effects_collection(ctx.scene), name, empty=False)
    target = placer.collection(home, "%s_%s%s" % (bike.name, label, suffix))
    bike[PART + kind] = target.name
    colour = finish.colour_of(bike)
    finish.paint(home, colour)
    finish.paint(target, colour)
    return target


def remover(ctx):
    """`remember(package)`: the material instance's master and template, read once."""
    from ..effects import effect_sources

    def remember(package):
        if package and package not in ctx.placer.materials:
            ctx.placer.materials[package] = effect_sources.material_info(Path(ctx.export_root), package,
                                                                         ctx.report)
    return remember


def place_cues(ctx, bike, target, cues, label, report, on_step=None):
    """Place each cue (the placer's cue form) on the bike in `target`, then shown. `on_step(label, fraction)` gives a
    progress line per cue. Returns {cue id: number of meshes placed}."""
    from ..effects import effect_sources, front_layer, particle_merge, placer
    from ..shading import heart, shader_assets
    for template in sorted({i.template for i in ctx.placer.materials.values() if i.template}):
        if template not in ctx.placer.templates:
            ctx.placer.templates[template] = heart.append_material(
                ctx, template, effect_sources.CATEGORY, "the %s's meshes that need it keep their imported materials"
                % label)
    suffix = placer.suffix_of(ctx)
    placed = {}
    for index, cue in enumerate(cues):
        if on_step is not None:
            on_step("%s %d/%d" % (label, index + 1, len(cues)), index / max(1, len(cues)))
        before = set(target.all_objects)
        line = placer.place_cue(ctx, cue, target, {CARRIER: bike}, suffix)
        if line:
            ctx.report.note("effect: %s %s" % (label, line))
        placed[cue["id"]] = sum(1 for o in target.all_objects if o not in before and o.type == "MESH")
    particle_merge.run(ctx)
    placer.release_particle_meshes(ctx)
    front_layer.route(ctx, ctx.scene)
    shader_assets.complete(ctx)
    set_visible(list(target.all_objects), ctx.scene, True)
    for category, message in ctx.report.warnings:
        report.warn(category, message)
    for note in ctx.report.notes:
        report.note(note)
    bpy.context.view_layer.objects.active = bike
    return placed
