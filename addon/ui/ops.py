"""Every operator the addon registers: the panel's, by area in the `ops_*` modules, and the ones other packages
define beside the code they drive."""

import bpy

from ..animation import notifies
from ..effects import afterimage, anchor_bake, curvetrail, dissolve_panel, effect_keys
from ..shading import face_shadow
from ..shading.monster import nightmare
from ..states import buff_states, controller_states, state_list
from . import ops_animation, ops_rig, ops_setup, ops_shading, ops_tears, ops_weapons, parts_list, picker

CLASSES = (
    ops_setup.WW_OT_pick_shader_blend, ops_setup.WW_OT_pick_compendium_blend, ops_setup.WW_OT_pick_model,
    ops_setup.WW_OT_pick_export_folder, parts_list.WW_OT_part_add, parts_list.WW_OT_part_remove,
    picker.WW_OT_find_model, picker.WW_OT_find_model_refresh, picker.WW_UL_models,
    ops_setup.WW_OT_reset_paths, ops_setup.WW_OT_run_setup,
    ops_setup.WW_OT_remove_character, ops_setup.WW_OT_open_report, ops_setup.WW_OT_check_export,
    ops_shading.WW_OT_toggle_viewport_compositor, ops_shading.WW_OT_toggle_outlines, ops_shading.WW_OT_mip_level,
    ops_shading.WW_OT_refresh_outlines, ops_shading.WW_OT_refresh_scene_effects, ops_shading.WW_OT_env_lights,
    ops_shading.WW_OT_update_scene_dependencies, ops_shading.WW_OT_switch_state, ops_shading.WW_OT_toggle_damage,
    ops_shading.WW_OT_refresh_materials, ops_shading.WW_OT_select_light,
    ops_shading.WW_OT_rebuild_see_through, ops_shading.WW_OT_remove_see_through,
    ops_rig.WW_OT_build_metarig, ops_rig.WW_OT_generate_rig, ops_rig.WW_OT_remove_rig, ops_rig.WW_OT_rig_chain,
    ops_rig.WW_OT_toggle_chain_bind, ops_rig.WW_OT_setup_face_panel, ops_rig.WW_OT_build_face,
    ops_animation.WW_OT_import_animation, ops_animation.WW_OT_import_face_curves,
    ops_animation.WW_OT_remove_animation,
    ops_animation.WW_OT_face_preset, ops_animation.WW_OT_clear_face_preset,
    ops_animation.WW_OT_bake_physics, ops_animation.WW_OT_clear_physics, ops_animation.WW_UL_physics_groups,
    ops_animation.WW_OT_keep_physics_preview, ops_animation.WW_OT_discard_physics_preview,
    ops_animation.WW_OT_show_collider, ops_animation.WW_OT_reset_collider, ops_animation.WW_OT_remove_collider,
    ops_animation.WW_OT_assign_collider_bone,
    ops_animation.WW_OT_read_physics_groups, ops_animation.WW_OT_add_state_block,
    ops_animation.WW_OT_remove_state_block, ops_animation.WW_OT_add_effect_block,
    ops_animation.WW_OT_remove_effect_block, ops_animation.WW_OT_retime_effect_block,
    ops_animation.WW_OT_select_effect_block,
    ops_animation.WW_OT_effect_block_visible, ops_animation.WW_OT_effect_block_look,
) + ops_weapons.CLASSES + nightmare.CLASSES + effect_keys.CLASSES + notifies.CLASSES + controller_states.CLASSES \
    + (buff_states.WW_OT_buff_state, face_shadow.WW_OT_retarget_face_shadow) + anchor_bake.CLASSES + state_list.CLASSES \
    + afterimage.CLASSES + curvetrail.CLASSES + dissolve_panel.CLASSES + ops_tears.CLASSES


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
