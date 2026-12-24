"""The add-on: import a Wuthering Waves character and wire up the recreated shader."""

from .animation import block_handle, physics_groups
from .effects import anchor_bake, volume_cloud_scene
from .ui import errors, game_icons, ops, ops_catalog, ops_library, ops_map, ops_mech, ops_objects, ops_recipes, ops_update, ops_vehicle, panel, panel_map, panel_mech, panel_objects, panel_vehicle, parts_list, picker, props, stepped
from .core import moved_export, prefs, updates
from .shading import camera_follow, glass, outline_follow, see_through, solid_view, texture_limit

_MODULES = (prefs, moved_export, updates, game_icons, stepped, texture_limit, outline_follow, camera_follow, see_through, solid_view, glass, block_handle, physics_groups, props, parts_list, picker, ops, ops_vehicle, ops_library, ops_catalog, ops_recipes, ops_update, panel,
            panel_vehicle, ops_map, panel_map, ops_mech, panel_mech, ops_objects, panel_objects, anchor_bake, volume_cloud_scene)


def register():
    for module in _MODULES:
        module.register()
    errors.guard_all(__name__)          # an unexpected error is one readable line, not a traceback


def unregister():
    for module in reversed(_MODULES):
        module.unregister()
