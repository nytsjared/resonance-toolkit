"""The game's display stage on a map scene: its bloom and its display curve with the colour grading.

A map imported into a scene with no display stage of its own gets the two compositor effects the character scene
carries: `WW_Bloom` (group `WW_GameBloom`) and `WW_GameTonemap` (group `WW_GameTonemap`), in this order, at the end of the
stack, on for render and preview. The view is set to Standard with no look, since the display curve already makes
the display values (another view transform would apply a second curve).

Nothing is added when any compositor effect of the scene already runs one of the two groups, whatever the effect's
name: the character scene's stack, a map imported again, or effects added by hand. Effects that are there are never
changed, moved or switched on, so one switched off on purpose stays off.

The groups are taken from the file when it has them, else appended from the shader .blend.
"""

import bpy

from ..core import naming

BLOOM, TONEMAP = "WW_GameBloom", "WW_GameTonemap"
ENTRIES = (("WW_Bloom", BLOOM), ("WW_GameTonemap", TONEMAP))


def _base(name):
    return naming.strip_suffix(name)


def present(scene):
    """The display-stage groups some compositor effect of the scene already runs."""
    return sorted({_base(e.node_group.name) for e in scene.compositor_effects
                   if e.node_group is not None and _base(e.node_group.name) in (BLOOM, TONEMAP)})


def _group(name, shader_blend):
    found = next((g for g in bpy.data.node_groups if g.bl_idname == "CompositorNodeTree" and _base(g.name) == name),
                 None)
    if found is not None or shader_blend is None:
        return found
    try:
        with bpy.data.libraries.load(str(shader_blend), link=False) as (src, dst):
            if name not in src.node_groups:
                return None
            dst.node_groups = [name]
    except OSError:
        return None
    return next((g for g in bpy.data.node_groups if g.bl_idname == "CompositorNodeTree" and _base(g.name) == name),
                None)


def ensure(scene, shader_blend=None, report=None, category="map"):
    """Add the display stage when the scene has none. Returns {"added": [entry names], "kept": [groups found],
    "missing": [groups not found]}."""
    result = {"added": [], "kept": present(scene), "missing": []}
    if result["kept"]:
        return result
    groups = {name: _group(name, shader_blend) for _entry, name in ENTRIES}
    result["missing"] = sorted(name for name, group in groups.items() if group is None)
    if result["missing"]:
        if report is not None:
            report.warn(category, "the game's display stage is not added: %s not in this file or the shader .blend; "
                                  "the scene shows Blender's own view" % ", ".join(result["missing"]))
        return result
    for entry_name, name in ENTRIES:
        effect = scene.compositor_effects.new(name=entry_name)
        effect.node_group = groups[name]
        effect.enable_for_render = True
        effect.enable_for_preview = True
        result["added"].append(entry_name)
    scene.render.use_compositing = True
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    if report is not None:
        report.note("the game's display stage was added to the compositor (bloom, then the display curve with the "
                    "colour grading), and the view set to Standard")
    return result
