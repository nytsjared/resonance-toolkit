"""Addon preferences: the remembered shader .blend, effect compendium, world .blend and export root."""

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty

from . import paths

# The addon's own package (this module sits one level below it), which Blender files the preferences under.
ADDON_PACKAGE = __package__.rpartition(".")[0]


def _export_root_changed(self, _context):
    """The open scene's missing pictures are read from the folder just chosen or typed."""
    from . import moved_export
    moved_export.find_pictures(self.export_root_override)


class WW_AddonPreferences(bpy.types.AddonPreferences):
    bl_idname = ADDON_PACKAGE

    shader_blend_path: StringProperty(
        name="Shader .blend",
        description="The .blend holding WW_Scene and the template materials. "
                    "Leave empty to use the add-on's own",
        subtype="FILE_PATH",
    )

    compendium_blend_path: StringProperty(
        name="Effect Compendium .blend",
        description="The .blend holding the per-character and per-effect node groups. "
                    "Leave empty to use the one beside the shader .blend, or the add-on's own",
        subtype="FILE_PATH",
    )

    world_blend_path: StringProperty(
        name="World .blend",
        description="The .blend holding the scene materials and map node groups that map import appends. "
                    "Leave empty to use the one beside the shader .blend, or the add-on's own",
        subtype="FILE_PATH",
    )

    export_root_override: StringProperty(
        name="Export Root",
        description="Folder holding the Client folder. Leave empty to detect it from the "
                    "model's path",
        subtype="DIR_PATH",
        update=_export_root_changed,
    )

    own_texture_limit: StringProperty(
        name="Own Texture Limit",
        description="Blender's texture limit as it was before a file's Scene Texture Size Limit replaced it, put "
                    "back when a file without one opens",
        options={"HIDDEN"},
    )

    cloud_card_family: EnumProperty(
        name="Cloud Card Family",
        description="Which of the two cloud sets an animation places when it carries both (Lili's "
                    "Stand1_Action02): the full PC M_CloudCard, or the cheaper PCOpt billboards",
        items=(("PC", "PC", "Full M_CloudCard clouds (the default)"),
               ("PCOpt", "PCOpt", "M_CloudCard_PCOpt camera-facing billboard clouds")),
        default="PC",
    )

    keep_window_drawn: BoolProperty(
        name="Keep the Window Drawn",
        description="During a long import, keep Blender's own window on screen when one step takes a few seconds, "
                    "instead of the frozen copy Windows puts in its place. Applies to the whole Blender session; "
                    "turning it off takes effect when Blender starts again",
        default=True,
        update=lambda self, context: _window_preference_changed(context),
    )

    game_icons: BoolProperty(
        name="Game Icons",
        description="Show the game's own icons on the panel headers, read from your export folder. "
                    "Where the export has none, Blender's icon is shown",
        default=True,
    )

    check_daily: BoolProperty(
        name="Check for Updates Once a Day",
        description="Look for a new version of the add-on on GitHub, at most once a day, a few seconds after Blender "
                    "starts. Needs Blender's Allow Online Access. Nothing is installed by itself",
        default=False,
    )

    def draw(self, context):
        from ..ui import ops_update
        layout = self.layout
        ops_update.draw(layout.box(), context)
        layout.prop(self, "check_daily")
        layout.prop(self, "shader_blend_path")
        layout.prop(self, "compendium_blend_path")
        layout.prop(self, "world_blend_path")
        layout.prop(self, "export_root_override")
        layout.prop(self, "cloud_card_family")
        layout.prop(self, "keep_window_drawn")
        layout.prop(self, "game_icons")
        layout.label(text="Leave the export root empty unless auto-detection gets it wrong",
                     icon="INFO")
        # The paths as resolved, with the export folder's button and Reset Paths.
        from ..ui import panel
        layout.separator(type="LINE")
        panel.draw_paths(layout, context)


def _window_preference_changed(context):
    from ..ui import stepped
    stepped.apply_window_preference(context)


def get(context=None):
    """The preferences, or None when the package is not registered as an addon.

    A script that imports the package straight off sys.path has no addon entry, so every
    caller has to cope with None and take its paths from its arguments instead.
    """
    context = context or bpy.context
    addon = context.preferences.addons.get(ADDON_PACKAGE)
    return addon.preferences if addon is not None else None


SAVED_NOTE = ("Blender's preferences were saved (Auto-Save Preferences is off), so the add-on's paths and library "
              "entry are kept; any other unsaved preference changes were saved with them")


def save(operator=None):
    """Write the preferences out if Blender is not doing it by itself, and say so through `operator`.

    There is no data path for this; `wm.save_userpref` is the only way, and it writes every unsaved preference, not
    only this add-on's. Returns True when it wrote them.
    """
    if bpy.app.background:
        return False
    if bpy.context.preferences.use_preferences_save:
        return False
    bpy.ops.wm.save_userpref()
    if operator is not None:
        operator.report({"INFO"}, SAVED_NOTE)
    return True


def blend_choice(part, context=None):
    """The path to use for the `part` file (`package.SHADER`, `COMPENDIUM`, `WORLD`), as text, or "" when none is known.

    The path set in the Preferences first, even when that file has gone missing, so the pre-check can name it. Without
    one: the file beside a shader .blend chosen in the Preferences, else the add-on's own copy. With a shader .blend
    chosen and no compendium beside it, the compendium stays unset: the two belong together, so the user is asked.
    """
    from . import package
    stored = get(context)
    if stored is None:
        return ""
    chosen = {package.SHADER: stored.shader_blend_path, package.COMPENDIUM: stored.compendium_blend_path,
              package.WORLD: stored.world_blend_path}
    if chosen[part]:
        return chosen[part]
    if part != package.SHADER and chosen[package.SHADER]:
        found = package.named_beside(chosen[package.SHADER], part)
        if found is None and part == package.WORLD:
            found = package.shipped(part)
    else:
        found = package.shipped(part)
    return str(found) if found is not None else ""


def _blend(part, context):
    path = paths.to_path(blend_choice(part, context))
    return path if path is not None and path.is_file() else None


def shader_blend(context=None):
    """The shader .blend to use, or None when there is none (`blend_choice`)."""
    from . import package
    return _blend(package.SHADER, context)


def compendium_blend(context=None):
    """The effect compendium to use, or None when there is none (`blend_choice`)."""
    from . import package
    return _blend(package.COMPENDIUM, context)


def world_blend_choice(context=None):
    """The world .blend chosen in the preferences, or None when it is unset or has gone missing."""
    prefs = get(context)
    if prefs is None:
        return None
    path = paths.to_path(prefs.world_blend_path)
    return path if path is not None and path.is_file() else None


def current_export_root(context=None):
    """The export folder chosen in the Preferences (the one holding `Client`), or None when none is chosen or it is gone."""
    prefs = get(context)
    root = paths.to_path(prefs.export_root_override) if prefs is not None else None
    return root if root is not None and root.is_dir() else None


def relocated(stored, context=None):
    """A stored export path, re-read under the export folder chosen in the Preferences when the stored one is gone
    (`paths.relocate`)."""
    return paths.relocate(stored, current_export_root(context))


def export_root(model_path, context=None):
    prefs = get(context)
    override = prefs.export_root_override if prefs is not None else None
    return paths.resolve_export_root(model_path, override)


def register():
    bpy.utils.register_class(WW_AddonPreferences)


def unregister():
    bpy.utils.unregister_class(WW_AddonPreferences)
