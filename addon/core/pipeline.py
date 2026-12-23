"""Stage order and the entry point every caller uses -- the operator and test scripts alike.

Each stage is a function taking the SetupContext and nothing else, so a script can call one
on its own. Only stage 1 aborts; later stages record to `ctx.report` and carry on.
"""

import bpy

from ..shading import (black_hole, char_hooks, distortion, effect_compendium, diamond, fire_dissolve, fire_hair, fur, fx, glass,
    heart, materials, milkway, outlines, routing, second_rim, sparkle, textures, values, water_sword, weapon_fx)
from ..importer import finish, mesh_split, model_import, scene_setup
from ..shading import hair_halftone
from . import context, json_read, modifiers, package, paths, prechecks, report as report_module, steps
from ..shading.monster import hair_wpo, monster_overlay, monster_pbr
from ..effects import placer, effect_sources, model_effects
from .context import SetupContext, SetupError  # noqa: F401  -- callers catch pipeline.SetupError


class PreCheckFailed(Exception):
    """Raised when a pre-check fails. `results` holds the failures."""

    def __init__(self, results):
        self.results = list(results)
        super().__init__("; ".join(
            "%s: %s" % (r.name, r.detail) if r.detail else r.name for r in self.results))


def new_context(model_path, shader_blend, export_root_override=None, report=None,
                compendium_blend=None, second_model=None, npc_parts=None, parts=None):
    """A SetupContext with its paths resolved. Touches no Blender data.

    `parts`: the Import panel's list of `.uemodel` files, or (path, join) pairs where the join is already known
    (Refresh Materials); the base is chosen from it (`part_list.order`) and `model_path` may be None. The older inputs
    still work: `second_model`, a split part of the same model; `npc_parts`, an NPC's or a monster's other parts,
    `model_path` being the base."""
    from ..importer import part_list
    joined = []
    if parts:
        known = [p for p in parts if isinstance(p, (tuple, list))]
        if known:
            if paths.to_path(model_path) is None:
                model_path, known = known[0][0], known[1:]
            joined = [context.part(paths.to_path(p), j) for p, j in known]
        else:
            base, others = part_list.plan([paths.to_path(p) for p in parts if p])
            model_path = base
            joined = [context.part(p, j) for p, j in others]
    model_path = paths.to_path(model_path)
    ctx = SetupContext(
        model_path=model_path,
        shader_blend=paths.to_path(shader_blend),
        export_root=paths.resolve_export_root(model_path, export_root_override),
        report=report,
        compendium_blend=paths.to_path(compendium_blend),
        second_model=paths.to_path(second_model),
        npc_parts=[paths.to_path(p) for p in (npc_parts or []) if p],
        parts=joined,
    )
    if ctx.export_root is None:
        ctx.report.warn("setup", "No '%s' folder above the model, so the export root is "
                                 "unknown; JSON texture paths will not resolve"
                                 % paths.CLIENT_DIR_NAME)
    return ctx


def check_parts(ctx):
    """The parts list's pre-check (`part_list.check`): every part's join decided on the context, or one failed
    CheckResult naming every problem."""
    from ..importer import part_list
    warnings = []
    decided, problems = part_list.check(ctx.model_path, [(p.path, p.join) for p in ctx.import_parts], ctx.export_root,
                                        warnings)
    for line in warnings:
        ctx.report.warn("setup", line)
    if problems:
        return prechecks.CheckResult(False, "Parts", "; ".join(problems))
    ctx.import_parts = [context.part(path, join) for path, join in decided]
    return prechecks.CheckResult(True, "Parts", ", ".join("%s (%s)" % (p.path.name, p.join) for p in ctx.import_parts))


def stage_1(ctx, verbose=True):
    """The pre-checks. Raises PreCheckFailed; returns every CheckResult otherwise."""
    from ..importer import bp_overrides
    bp_overrides.forget()           # an export written again since the last run is read fresh
    bp_overrides.force(ctx.model_path, getattr(ctx, "slot_override", None))     # slots a caller sets itself
    results = prechecks.run(ctx.model_path, ctx.shader_blend)
    if ctx.import_parts:
        results.append(check_parts(ctx))
    if verbose:
        print("Resonance Toolkit: pre-checks")
        for result in results:
            print("Resonance Toolkit:   " + str(result))
        print("Resonance Toolkit:   export root -- %s" % (ctx.export_root or "not detected"))
    failed = prechecks.failures(results)
    if failed:
        raise PreCheckFailed(failed)
    version_lines(ctx, verbose)
    return results


def version_lines(ctx, verbose=True):
    """A report line for a shader or compendium file that is older than this add-on, or carries no version.

    Only a warning: an older file still sets up what it has, and the lines it lacks are reported where they are met.
    """
    from . import export_layout
    if export_layout.old_layout(ctx.export_root):
        ctx.report.warn("setup", export_layout.OLD_LAYOUT_HINT)
        if verbose:
            print(package.LOG + "  " + export_layout.OLD_LAYOUT_HINT)
    compendium = effect_compendium.compendium_path(ctx.shader_blend, getattr(ctx, "compendium_blend", None))
    for blend, part in ((ctx.shader_blend, package.SHADER), (compendium, package.COMPENDIUM)):
        line = package.check(blend, part)
        if line:
            ctx.report.warn("setup", line)
            if verbose:
                print(package.LOG + "  " + line)


def stage_2(ctx, verbose=True):
    """The template scene, then the model import."""
    scene = scene_setup.run(ctx)
    from ..shading import shader_assets
    shader_assets.complete(ctx)        # the templates' images from the export, before stage 5 copies them
    if verbose:
        print("Resonance Toolkit: scene %s active, %d scene(s) in the file"
              % (scene.name, len(bpy.data.scenes)))
    if steps.stepping():
        # In steps the raw model goes to a hidden collection until stage 7 sorts it, so the viewport doesn't draw it
        # (and compile its half-built materials) at every pause.
        from . import scene_state
        layer = bpy.context.view_layer
        if layer is None or layer.id_data != scene:
            layer = scene.view_layers[0]
        ctx.holding = scene_state.Holding(layer, HOLDING_NAME)
    armature, mesh = model_import.run(ctx)
    if ctx.mesh is None:                # nothing later can run without the model's mesh
        raise SetupError("the import of %s brought no mesh (a broken export, or the model importer failed)"
                         % getattr(ctx.model_path, "name", ctx.model_path))
    if verbose:
        print("Resonance Toolkit: character %s" % (ctx.character or "unknown"))
        print("Resonance Toolkit:   mesh     %s" % (mesh.name if mesh else "none"))
        print("Resonance Toolkit:   armature %s" % (armature.name if armature else "none"))
    return armature, mesh


def stage_3(ctx, verbose=True):
    """Read the material JSONs. No Blender state is touched here."""
    material_jsons = json_read.run(ctx)
    if verbose:
        print("Resonance Toolkit: %d material JSON(s), %s shading"
              % (len(material_jsons), ctx.generations))
        for name, material in material_jsons.items():
            print("Resonance Toolkit:   %-40s %2d textures, %2d scalars, %2d colors, %2d switches%s"
                  % (name, len(material.textures), len(material.scalars),
                     len(material.colors), len(material.switches),
                     ", _HET Mask" if material.het_mask else ""))
    return material_jsons


def stage_4(ctx, verbose=True):
    """Load the textures the routing places, and set their image settings."""
    images = textures.run(ctx)
    fur.load_textures(ctx)
    if verbose:
        by_space = {}
        for image in images.values():
            space = image.colorspace_settings.name
            by_space[space] = by_space.get(space, 0) + 1
        print("Resonance Toolkit: %d image(s) loaded -- %s"
              % (len(images),
                 ", ".join("%d %s" % (n, s) for s, n in sorted(by_space.items()))))
    return images


def stage_5(ctx, verbose=True):
    """One object per material, the materials, the compendium's and the other effects' groups, texture
    assignment, then the outline copies.

    The compendium arrives between the materials and the assignment: `XingHen` reaches the shared `XingStar`
    group, and the assignment can only fill a group that is already in the file.
    """
    # One object per material, before the copies are assigned.
    mesh_split.run(ctx)
    heart.prepare(ctx)              # a template the material setup has to find
    black_hole.prepare(ctx)         # likewise
    distortion.prepare(ctx)         # likewise
    monster_overlay.prepare(ctx)    # the SP distortion overlays
    model_effects.prepare(ctx)         # the M_Refraction_CM template
    if not getattr(ctx, "related", False):
        effect_sources.prepare(ctx)         # the effect placer's plan and its templates
    monster_pbr.prepare(ctx)        # the PBR monster template, from the shader .blend
    hair_wpo.prepare(ctx)           # the M_Char_WPOHair template, from the compendium
    from ..shading import weapon_sp
    weapon_sp.prepare(ctx)          # the M_Weapon_SP template, from the compendium
    from ..shading import irid_hue
    irid_hue.prepare(ctx)           # the M_AdvancedEffect_IridHueShift template, from the compendium
    from ..shading import motor
    motor.prepare(ctx)              # the M_Motor_Com template, from the compendium
    from ..shading import jaeger
    jaeger.prepare(ctx)             # the mech template, from the compendium
    made = materials.build(ctx)
    effect_compendium.prepare(ctx)
    fur.prepare(ctx)
    fire_hair.prepare(ctx)
    glass.prepare(ctx)
    fx.prepare(ctx)
    char_hooks.prepare(ctx)         # crystal and view-angle tint: who gets them, the groups
    sparkle.prepare(ctx)
    second_rim.prepare(ctx)         # groups and the frames' recipe
    milkway.prepare(ctx)            # NG_MilkWay: who gets it, the groups and the frame's recipe
    weapon_fx.prepare(ctx)          # the weapon effects' noise groups
    fire_dissolve.prepare(ctx)      # which materials dissolve, the groups
    water_sword.prepare(ctx)        # the water sword's materials and groups
    materials.assign(ctx)
    model_effects.extra_sections(ctx)  # effect MIs a section draws as extra materials (rows with `extra_sections`)
    # The outline copies, from the `_OL` JSONs.
    outlines.prepare(ctx)
    weapon_fx.drawn_shells(ctx)     # a weapon imported as drawn: its effect layer in place of the outline
    for name, material in made.items():
        if heart.is_heart(ctx.json[name]):
            heart.unused_keys(ctx, name, material)
    if verbose:
        print("Resonance Toolkit: %d material(s), %d outline copies"
              % (len(made), len(ctx.outlines)))
        for name, material in made.items():
            print("Resonance Toolkit:   %-40s -> %s" % (name, material.name))
    return made


def stage_6(ctx, verbose=True):
    """JSON values onto the group inputs, the Tacet Mark nodes and the other effects, then the chain spaced out."""
    # Fire hair first, so the value pass sets the NG_Translucency it brings to old hair.
    fire_hair.run(ctx)
    translucency = values.run(ctx)
    distortion.write_values(ctx)
    from ..states import controllers
    controllers.run(ctx)            # before the model-material fill reads the values
    model_effects.run(ctx)
    from ..shading import weapon_sp
    weapon_sp.run(ctx)              # M_Weapon_SP weapon and prop slots
    from ..shading import irid_hue
    irid_hue.run(ctx)               # M_AdvancedEffect_IridHueShift weapon slots
    from ..shading import spectralrift
    spectralrift.run(ctx)           # M_Char_Spectralrift overlays
    from ..shading import motor
    motor.run(ctx)                  # M_Motor_Com vehicle slots
    from ..shading import jaeger
    jaeger.run(ctx)                 # M_Jaeger_Com mech slots
    marks = effect_compendium.run(ctx)
    fur.run(ctx, translucency)
    glass.run(ctx)
    from ..shading import heta
    heta.run(ctx)                   # the _HETA values onto the V2 group, the stencil stamp onto NG_Translucency
    fx.run(ctx)
    char_hooks.run(ctx)             # before Sparkle, which reads the region mask
    sparkle.run(ctx)
    # chain.py puts every colour effect in its fixed order, whatever order these run in.
    second_rim.run(ctx)
    milkway.run(ctx)                # NG_MilkWay (chain.py places it, whatever the order)
    monster_pbr.run(ctx)            # the Titan Second rules, settings
    weapon_fx.run(ctx)              # the weapon effects
    water_sword.run(ctx)            # after the value pass: the sword's colour, coverage and glow
    diamond.const_mr(ctx)           # constant Metallic / Roughness
    # The last effect: NG_ELayerApply ends the chain, just before NG_Translucency.
    fire_dissolve.run(ctx)
    # Last, once every effect is in: space the effect nodes out.
    from ..shading import scene_colors
    scene_colors.run(ctx)           # last of the values: it keeps each material's colours as its defaults
    from . import layout
    laid = layout.run(ctx)
    controllers.finish(ctx)         # copies of finished character materials
    if verbose:
        if laid:
            print("Resonance Toolkit: effect nodes laid out on %d material(s)" % len(laid))
        on = [n for n, t in translucency.items() if t]
        print("Resonance Toolkit: values written; UseTranslucent on %s"
              % (", ".join(routing.part_of(n) or n for n in on) if on else "nothing"))
        print("Resonance Toolkit: %s on %s"
              % (effect_compendium.XINGHEN_GROUP,
                 ", ".join(routing.part_of(n) or n for n in marks) if marks else "nothing"))
    return translucency


def stage_7(ctx, verbose=True):
    """Modifiers and the head directions, the scene finishing, then what needs the sorted collections: the black hole,
    the monster overlays, the placed effects, the scene states and the face shadow."""
    modifiers.run(ctx)
    hair_halftone.bind_head(ctx)           # after the head is known: the hair dots hang from it
    model_effects.strip_modifiers(ctx)     # effect models keep the Armature only
    bangs = finish.run(ctx)
    from ..shading import spectralrift
    spectralrift.finish(ctx)               # its overlays' light vectors and collection, no shadow
    # After the finishing purge, which would otherwise see them first.
    black_hole.add_objects(ctx)
    # After the collections are sorted, before the distortion scene state.
    monster_overlay.run(ctx)
    # After the finishing purge, before the scene states read the collections.
    placer.add_objects(ctx)
    # After the collections are sorted, from the whole scene.
    glass.scene_state(ctx.scene, ctx.report)
    from ..shading import heta
    heta.scene_state(ctx.scene, ctx.report)
    black_hole.scene_state(ctx.scene, ctx.report)
    distortion.scene_state(ctx.scene, ctx.report)
    from ..shading import face_shadow
    face_shadow.run(ctx)                # caster, light pair, Face / Eye receivers
    from ..effects import foliage_scene
    foliage_scene.add_interactors_if_foliage(ctx)  # every character pushes the scene's foliage, when it has some
    from ..states import npc_look
    npc_look.apply(ctx)                 # a picked NPC look starts in its own materials
    materials.hide_empty(ctx)           # a part on M_Empty draws nothing
    from ..shading import see_through
    see_through.run(ctx)                # the eyes and brows seen through the hair (not for placed models)
    from ..states import shown_at_import
    shown_at_import.run(ctx)            # the controllers a model's table switches on at import
    if verbose:
        for obj in mesh_split.objects(ctx):
            print("Resonance Toolkit: %s modifiers %s"
                  % (obj.name, ", ".join(m.name for m in obj.modifiers)))
        print("Resonance Toolkit: collections %s"
              % ", ".join(c.name for c in ctx.scene.collection.children_recursive))
        print("Resonance Toolkit: bangs %s" % (bangs.name if bangs else "not split"))
    if not getattr(ctx, "related", False):
        from ..effects import related
        related.drop_own_copy(ctx)  # the model is already placed: one copy in the scene
        finish.select_character(ctx)    # the placer's imports leave their own armature active
    return bangs


def stage_8(ctx, verbose=True):
    """The report datablock. The status-bar line is the operator's job."""
    text = report_module.write_datablock(ctx)
    if verbose:
        print("Resonance Toolkit: %s -- %s" % (text.name, ctx.report.summary()))
        for category, messages in ctx.report.by_category().items():
            print("Resonance Toolkit:   %-9s %d" % (category, len(messages)))
    return text


STAGES = {
    1: stage_1,
    2: stage_2,
    3: stage_3,
    4: stage_4,
    5: stage_5,
    6: stage_6,
    7: stage_7,
    8: stage_8,
}

LAST_STAGE = max(STAGES)
# What each stage does, in the words a progress line shows.
STAGE_LABELS = {1: "checking the files", 2: "importing the model", 3: "reading the materials",
                4: "loading the textures", 5: "building the materials", 6: "setting the material values",
                7: "modifiers, effects and the scene", 8: "writing the report"}


def run(ctx, stages=None, verbose=True, on_stage=None):
    """Run the given stage numbers in order (all implemented ones by default). `on_stage(index, count, label)`, when
    given, is called before each stage (a progress line)."""
    return steps.run_stages(run_steps(ctx, stages, verbose), on_stage)


HOLDING_NAME = "Importing the character"


def _close_holding(ctx):
    """The raw model back where a run at once has it (`scene_state.Holding.close`), before stage 7 sorts it."""
    holding = getattr(ctx, "holding", None)
    if holding is not None:
        holding.close()
        ctx.holding = None


def run_steps(ctx, stages=None, verbose=True):
    """`run` as a job (`core/steps.py`): yields (index, count, label) before each stage, returns `ctx`."""
    try:
        return (yield from _run_steps(ctx, stages, verbose))
    finally:
        _close_holding(ctx)


def _run_steps(ctx, stages, verbose):
    from . import timing
    with json_read.cache_scope():
        numbers = sorted(stages if stages is not None else STAGES)
        for index, number in enumerate(numbers):
            stage = STAGES.get(number)
            if stage is None:
                raise ValueError("stage %s is not implemented yet" % number)
            yield index, len(numbers), STAGE_LABELS.get(number, "stage %d" % number)
            if number >= 7:
                _close_holding(ctx)
            stage(ctx, verbose=verbose)
            timing.mark("stage %d" % number)
        from ..shading import shader_assets
        shader_assets.complete(ctx)        # again, for the node groups the later stages appended
        if stages is None or 7 in stages:
            # What the run built, kept on each material: Refresh Materials tells the user's hand edits from it.
            materials.record_built(ctx)
        if getattr(ctx, "outlines", None) and getattr(ctx, "armature", None) is not None:
            # Last, once every step has set its outline switches: the motion seconds follow the frame where a motion
            # is on (a later step can turn one on after the outline was added).
            for obj in ctx.armature.children_recursive:
                if obj.type == "MESH":
                    outlines.sync_time(obj, ctx.scene)
    return ctx
