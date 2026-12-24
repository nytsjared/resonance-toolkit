"""The addon's panels: 3D Viewport ▸ Sidebar ▸ RK WuWa, one short panel per job.

Import first (with Get Started until the add-on's files are found), then the panels of the selected character --
Look, Rig, Weapon, Animation, Face, Physics, Blocks, Effect Tools, Clean Up -- each naming the character on the right
of its header and acting on it (`state_list.chosen`, any kind), then the file-wide Scene and the add-on's Updates,
closed. A panel only draws
when it applies; a control that could apply but cannot run now is greyed, its tooltip saying why. On and off settings
are checkboxes whose properties read the real state (`props`). The paths are in the add-on's Preferences. Each panel
can be collapsed, pinned or reordered with Blender's own panel tools.
"""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty

from ..core import kinds, naming, package, paths, prefs
from ..effects import afterimage, curvetrail, dissolve_panel, effect_fog, placeholder
from ..face import face_curves, face_presets
from ..rig import metarig, modes, rig_generate, skeleton
from ..shading import mipmaps, texture_limit
from ..states import state_list
from . import game_icons, ops_catalog, ops_library, ops_recipes, ops_setup, ops_tears, ops_update, parts_list, status

CATEGORY = package.SIDEBAR_TAB
# The first row's icon by the model's kind.
KIND_ICONS = {"role": "USER", "npc": "COMMUNITY", "monster": "GHOST_ENABLED", "weapon": "MOD_ARRAY", "prop": "OBJECT_DATA"}


def character(context):
    """The character the per-character panels name and act on."""
    return state_list.chosen(context)


def name_of(armature):
    from ..core import multi
    return multi.character_of(armature) or naming.strip_suffix(armature.name)


def split_row(layout, label):
    """A row drawn like a property split: the label right-aligned in the left 40 %, the value column returned."""
    split = layout.split(factor=0.4)
    left = split.row()
    left.alignment = "RIGHT"
    left.label(text=label)
    return split.row(align=True)


def status_row(layout, line, icon, text_name=None):
    """A full-width status line with the button that opens its text."""
    row = layout.row(align=True)
    row.label(text=line, icon=icon)
    button = row.operator("ww.open_report", text="", icon="TEXT")
    if text_name:
        button.name = text_name


def remove_row(layout, idname, text, icon="TRASH"):
    """A destructive button on a row of its own, drawn in red. Every one of them asks before it removes."""
    row = layout.row()
    row.alert = True
    return row.operator(idname, text=text, icon=icon)


class Panel:
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = CATEGORY

    header_icon = "NONE"
    game_icon = None            # the game's icon shown instead once the export has it (`game_icons`)

    def draw_header(self, context):
        if self.header_icon != "NONE":
            game_icons.draw(self.layout, context, self.game_icon, self.header_icon)


class CharacterPanel(Panel):
    """A panel that acts on the selected character, which Look names at its top."""

    @classmethod
    def poll(cls, context):
        return character(context) is not None

    @staticmethod
    def armature(context):
        return character(context)


# ---------------------------------------------------------------------- Import

def setup_state(context):
    """[(label, done, operator to fix it or None, its button text)] for Get Started: the export folder, the shader
    file, the effects file and the model library. The library is optional."""
    addon_prefs = prefs.get(context)
    if addon_prefs is None:
        return []
    from ..library import asset_library
    export_root = parts_list.export_root(context.scene, addon_prefs.export_root_override)
    shader = paths.to_path(prefs.blend_choice(package.SHADER, context))
    compendium = paths.to_path(prefs.blend_choice(package.COMPENDIUM, context))
    return [
        ("Export folder", export_root is not None, "ww.pick_export_folder", "Choose Export Folder"),
        ("Shader file", bool(shader and shader.is_file()), "ww.pick_shader_blend", "Choose Shader File"),
        ("Effects file", bool(compendium and compendium.is_file()), "ww.pick_compendium_blend",
         "Choose Effects File"),
        ("Model library (optional)", asset_library.state() == "ready", None, ""),
    ]


def needs_start(context):
    """Get Started shows until the three files the import needs are set."""
    found = setup_state(context)
    return bool(found) and not all(done for _label, done, idname, _text in found if idname is not None)


def draw_get_started(layout, context):
    """The first-run checklist: what is set, a button for what is not, and the Studio steps that come first."""
    box = layout.box()
    box.label(text="Get Started", icon="INFO")
    column = box.column(align=True)
    column.label(text="First, in Resonance Toolkit: Studio:")
    for step in ("1. Characters: export a character", "2. Essentials: Shader assets, with Model names",
                 "3. Essentials: Thumbnails (optional)"):
        column.label(text=step)
    column.label(text="The add-on guide has details")
    box.separator(type="LINE")
    for label, done, idname, text in setup_state(context):
        if done or idname is None:
            box.label(text=label, icon="CHECKMARK" if done else "DOT")
        else:
            box.operator(idname, text=text, icon="FILEBROWSER")
    box.label(text="Then choose a model and press Run Setup", icon="NONE")


class WW_PT_import(Panel, bpy.types.Panel):
    bl_label = "Import"
    header_icon = "IMPORT"
    game_icon = "SP_FuncIconPreDownload"
    bl_order = 0

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        ops_update.draw_notice(layout, context)
        if needs_start(context):
            draw_get_started(layout, context)
        # The ways to choose a model (the shelf and Find Model), then one list of parts: each row the part's name (it
        # opens Find Model for that row; its tooltip the path), the file browser and X; then Add Part. No path
        # field: at sidebar width a path shows a few characters, clipped in the middle.
        ops_library.draw_line(layout, context)
        found = parts_list.items(scene)
        for index, item in enumerate(found):
            row = layout.row(align=True)
            icon = KIND_ICONS.get(kinds.kind_of(paths.to_path(item.path)), "OBJECT_DATA") if index == 0 else "NONE"
            pick = row.operator("ww.find_model", text=parts_list.row_name(scene, index), icon=icon)
            pick.caller, pick.index = "REPLACE", index
            row.operator("ww.pick_model", text="", icon="FILEBROWSER").index = index
            row.operator("ww.part_remove", text="", icon="X").index = index
        row = layout.row(align=True)
        row.operator("ww.find_model", text="Add Part" if found else "Add Model", icon="ADD").caller = "ADD"
        row.operator("ww.pick_model", text="", icon="FILEBROWSER").index = -1

        # Run Setup, with Check Export beside it: what the export lacks for the chosen model, before anything is
        # imported; its result lines under it.
        from . import stepped
        if not stepped.draw_busy(layout):           # a long button running: its progress in place of Run Setup
            run = layout.row(align=True)
            run.scale_y = 1.4
            run.operator("ww.run_setup", icon="PLAY")
            run.operator("ww.check_export", text="", icon="CHECKBOX_HLT")
        checked = ops_setup.export_check_text(context)
        if checked is not None:
            from ..importer import export_check
            for number, (line, icon) in enumerate(export_check.result_lines(checked)):
                if number == 0:
                    status_row(layout, line, icon, checked.name)
                else:
                    layout.label(text=line, icon=icon)
        # The selected character's last setup, in one line; the whole report a click away.
        text = ops_setup.report_text(context)
        if text is not None:
            from ..core import report
            line, icon = report.short_line(text)
            status_row(layout, line, icon)


# ---------------------------------------------------------------------- Look

class WW_PT_look(CharacterPanel, bpy.types.Panel):
    bl_label = "Look"
    header_icon = "SHADING_RENDERED"
    game_icon = "SP_IconShopSkin"
    bl_order = 1

    def draw(self, context):
        armature = self.armature(context)
        layout = self.layout
        layout.label(text=name_of(armature), icon="OUTLINER_OB_ARMATURE")  # the panels below act on it
        # A pop-over, so the list stays open while picking.
        layout.popover(panel=state_list.WW_PT_state_list.bl_idname, icon="UV_SYNC_SELECT",
                       text=armature.get(state_list.LABEL_PROPERTY, "Default"))
        left = state_list.skipped(state_list.notes_of(armature))
        if left:
            layout.label(text="%d not built" % len(left), icon="INFO")
        split_row(layout, "Mipmaps").operator_menu_enum(
            "ww.mip_level", "level", text=mipmaps.label(mipmaps.level_of(armature)))
        from ..core import modifiers
        from ..shading import damage
        has_outlines = bool(modifiers.outline_modifiers(armature))
        shows_damage = damage.applies(armature)
        if has_outlines or shows_damage:
            column = layout.column(heading="Show")
            column.use_property_split = True
            column.use_property_decorate = False
            if has_outlines:
                column.prop(armature, "ww_ui_outlines", text="Outlines")
            if shows_damage:
                column.prop(armature, "ww_ui_damage", text="Damage")
        column = layout.column(heading="Lights")
        column.use_property_split = True
        column.use_property_decorate = False
        column.prop(armature, "ww_ui_env_lights", text="Scene")
        draw_light(layout, context, armature)
        draw_face_look(layout, armature)
        draw_wet(layout, armature)
        draw_tears(layout, armature)
        draw_see_through(layout, armature)
        draw_colors(layout, armature)


def draw_light(layout, context, armature):
    """The light the toon shading reads: not a Blender light but the `Light Direction` empty, the scene's or the
    character's own. Its name with a button that selects it, its rotation, and Own: Light."""
    from ..shading import own_light
    header, body = layout.panel("ww_light", default_closed=False)
    header.label(text="Light")
    if body is None:
        return
    light = own_light.light_for(context.scene, armature)
    body.use_property_split = True
    body.use_property_decorate = False
    row = split_row(body, "Direction")
    row.label(text=light.name if light is not None else "none in the scene",
              icon="LIGHT_SUN" if light is not None else "ERROR")
    row.operator("ww.select_light", text="", icon="RESTRICT_SELECT_OFF")
    if light is not None:
        body.prop(light, "rotation_euler", text="Rotation")
    body.column(heading="Own").prop(armature, "ww_ui_own_light", text="Light")
    note = body.row()
    note.active = False
    note.label(text="Blender lights do not move it", icon="INFO")


def draw_colors(layout, armature):
    """The character's colours, in a closed section: its own, the map's (World), or with neither the Scene panel's."""
    from ..shading import scene_colors
    header, body = layout.panel("ww_own_colors", default_closed=True)
    header.label(text="Colors")
    if body is None:
        return
    body.use_property_split = True
    body.use_property_decorate = False
    row = body.row(heading="Colors", align=True)
    row.prop(armature, "ww_ui_own_colors", text="Own", toggle=True)
    row.prop(armature, "ww_ui_world_colors", text="World", toggle=True)
    world = armature.ww_ui_world_colors
    column = body.column()
    column.active = armature.ww_ui_own_colors or world
    column.prop(armature, "ww_ui_color_ambient", text="Ambient")
    rest = column.column()
    rest.enabled = not world
    for color, label in (("shadow", "Shadow"), ("light", "Light")):
        rest.prop(armature, "ww_ui_color_" + color, text=label)
    if scene_colors.has_rim(armature):
        rest.prop(armature, "ww_ui_color_rim", text="Rim")
    if world:
        from ..maps import map_charlight
        body.prop(armature, map_charlight.FOLLOW, text="Follow the Sun")
        draw_world_note(body, context_scene())


def context_scene():
    import bpy
    return bpy.context.scene


def draw_world_note(layout, scene):
    """Under a World option: why nothing changes when the scene holds no map."""
    from ..maps import map_time
    if map_time.stored(scene) is None:
        note = layout.row()
        note.active = False
        note.label(text="No map imported: the colors stay as they are", icon="INFO")


def draw_face_look(layout, armature):
    """The face's custom shadow and blush, in a closed section: the user's choice, not the game's."""
    from ..shading import face_look
    if not face_look.applies(armature):
        return
    header, body = layout.panel("ww_face_look", default_closed=True)
    header.label(text="Face")
    if body is None:
        return
    body.use_property_split = True
    body.use_property_decorate = False
    if face_look.sockets(armature, face_look.SHADOW):
        body.column(heading="Shadow").prop(armature, "ww_ui_face_shadow", text="Custom")
        row = body.row()
        row.active = armature.ww_ui_face_shadow
        row.prop(armature, "ww_ui_face_shadow_type", text="Type")
    if face_look.has_blush(armature):
        body.prop(armature, "ww_ui_blush_type", text="Blush")
        body.prop(armature, "ww_ui_blush", text="Amount", slider=True)


def draw_wet(layout, armature):
    """The wet look: a switch, how wet, and following the scene's rain, in a closed section."""
    from ..shading import wet
    if not wet.applies(armature):
        return
    header, body = layout.panel("ww_wet", default_closed=True)
    header.label(text="Wet")
    if body is None:
        return
    body.use_property_split = True
    body.use_property_decorate = False
    body.column(heading="Look").prop(armature, "ww_ui_wet", text="Wet")
    if not wet.textures_available(armature):
        body.label(text="Rain textures not found in the export folder", icon="INFO")
    column = body.column()
    column.use_property_decorate = True
    column.active = armature.ww_ui_wet
    column.prop(armature, "ww_ui_wetness", text="Wetness", slider=True)
    column.prop(armature, "ww_ui_wet_dark", text="Wet Darkness", slider=True)
    column.prop(armature, "ww_ui_wet_face_rim", text="Face wet: rim only (game look)")
    row = body.row()
    row.active = armature.ww_ui_wet
    row.prop(armature, "ww_ui_wet_rain", text="Follow scene rain")


def draw_tears(layout, armature):
    """Tears placed at the 3D cursor, in a closed section: only on a character with a face."""
    from ..effects import tears
    if not tears.parts(armature).get("Face"):
        return
    ops_tears.draw(layout, armature)


def draw_see_through(layout, armature):
    """The eyes and brows seen through the hair: the buttons that make the copies again or take them away."""
    from ..shading import see_through
    if not see_through.copies_of(armature):
        return
    header, body = layout.panel("ww_see_through", default_closed=True)
    header.label(text="See-Through")
    if body is None:
        return
    body.operator("ww.rebuild_see_through", text="Rebuild See-Through", icon="FILE_REFRESH")
    body.operator("ww.remove_see_through", text="Remove See-Through", icon="X")


# ---------------------------------------------------------------------- Rig

class WW_PT_rig(CharacterPanel, bpy.types.Panel):
    bl_label = "Rig"
    header_icon = "OUTLINER_OB_ARMATURE"
    game_icon = "SP_IconSynthesis"
    bl_order = 2

    @classmethod
    def poll(cls, context):
        armature = character(context)
        return armature is not None and (skeleton.imported_of(armature) is armature
                                         or skeleton.is_refused(armature))

    def draw(self, context):
        armature = self.armature(context)
        layout = self.layout
        if skeleton.is_refused(armature):
            column = layout.column(align=True)
            column.enabled = False
            column.label(text="No rig for this model:", icon="INFO")
            column.label(text="it has no human body", icon="BLANK1")
            return
        name = skeleton.character_of(armature)
        generated = rig_generate.existing(name)
        built = metarig.existing(name)
        if generated is None:
            # Generate Rig builds the metarig too.
            layout.operator("ww.generate_rig", icon="OUTLINER_OB_ARMATURE")
            if built is not None:
                split_row(layout, "Metarig").label(text=built.name, icon="CHECKMARK")
        else:
            split_row(layout, "Rig").label(text=generated.name, icon="CHECKMARK")
            layout.operator("ww.rig_chain", text="Rig Bone Chain", icon="IPO_EASE_IN_OUT")
        status.draw(layout, armature, "Rig")


# ---------------------------------------------------------------------- Weapon

class WW_PT_weapon(CharacterPanel, bpy.types.Panel):
    bl_label = "Weapon"
    header_icon = "TOOL_SETTINGS"
    game_icon = "SP_IconArchiveWeapon"
    bl_order = 3
    bl_options = {"DEFAULT_CLOSED"}

    @staticmethod
    def armature(context):
        # The character found anywhere in the selection, so the panel stays while its weapon model is active.
        from . import ops_weapons
        return ops_weapons.chosen(context)[0]

    @classmethod
    def poll(cls, context):
        from . import ops_weapons
        armature = cls.armature(context)
        return armature is not None and ops_weapons.missing_file(armature) is None

    def draw(self, context):
        layout = self.layout
        layout.operator("ww.attach_weapon", icon="TOOL_SETTINGS")
        layout.operator("ww.attach_hulu", icon="EXTERNAL_DRIVE")
        layout.operator("ww.detach_weapon", icon="UNLINKED")


# ---------------------------------------------------------------------- Animation

class WW_PT_animation(CharacterPanel, bpy.types.Panel):
    """The clip and what it brings: Import Animation, then Import Effects with its options under it."""
    bl_label = "Animation"
    header_icon = "ACTION"
    game_icon = "SP_TabIconAction"
    bl_order = 4

    def draw(self, context):
        armature = self.armature(context)
        layout = self.layout
        layout.operator("ww.import_animation", icon="IMPORT")
        status.draw(layout, armature, "Animation")
        layout.operator("ww.import_animation_effects", text="Import Effects", icon="PARTICLES")
        status.draw(layout, armature, "Effects")
        draw_effect_options(layout, context)


def draw_effect_options(layout, context):
    """What Run Setup and Import Effects place, and how, in a closed section under Import Effects."""
    header, body = layout.panel("ww_effect_options", default_closed=True)
    header.label(text="Effect Options")
    if body is None:
        return
    scene = context.scene
    body.prop(scene, "ww_import_related", text="Blueprint Meshes")
    if kinds.kind_of(parts_list.first_path(scene)) == kinds.MONSTER:
        row = body.row()
        row.active = scene.ww_import_related
        row.prop(scene, "ww_import_kpose", text="Display Pose")
    body.prop(scene, "ww_animate_materials", text="Animate Materials")
    body.prop(scene, "ww_merge_particles", text="Merge Particles")
    body.prop(scene, "ww_particle_streams", text="Particle Streams")
    column = body.column()
    column.use_property_split = True
    column.use_property_decorate = False
    age = column.row()
    # Inactive, not disabled, while animating: Unkey Effects still uses it.
    age.active = not scene.ww_animate_materials
    age.prop(scene, "ww_material_age", text="Age")
    column.prop(scene, "ww_decal_age", text="Decals")
    body.prop(scene, effect_fog.ENABLE_PROPERTY)


# ---------------------------------------------------------------------- Face

class WW_PT_face(CharacterPanel, bpy.types.Panel):
    """The face: its panel of sliders, a held expression and the face clips."""
    bl_label = "Face"
    header_icon = "MONKEY"
    game_icon = "SP_FuncIconRole"
    bl_order = 5
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        armature = character(context)
        return armature is not None and bool(face_curves.meshes(armature))

    def draw(self, context):
        armature = self.armature(context)
        layout = self.layout
        layout.operator("ww.setup_face_panel", icon="USER")
        status.draw(layout, armature, "Face")
        row = layout.row(align=True)
        row.operator("ww.face_preset", text=armature.get(face_presets.NAME) or "Expression", icon="MONKEY")
        ops_catalog.browse_button(row, "expressions", text="")
        row.operator("ww.clear_face_preset", text="", icon="X")
        layout.operator("ww.import_face_curves", text="Face Animation", icon="IMPORT")


# ---------------------------------------------------------------------- Physics

class WW_PT_physics(CharacterPanel, bpy.types.Panel):
    """The chain physics: the bake, its groups and the chain bind."""
    bl_label = "Physics"
    header_icon = "PHYSICS"
    game_icon = "SP_IconFlySkin"
    bl_order = 6
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        from . import ops_animation
        return (ops_animation.physics_armature(context) or ops_animation.without_physics(context)) is not None

    def draw(self, context):
        from . import ops_animation
        armature = self.armature(context)
        layout = self.layout
        if ops_animation.physics_armature(context) is None:
            column = layout.column(align=True)
            column.active = False
            column.label(text="The export has no physics files for this character", icon="INFO")
            column.label(text="Export the character again in the Studio", icon="BLANK1")
            column.label(text="(a few characters have none in the game)", icon="BLANK1")
            return
        draw_estimate(layout, armature)
        row = layout.row(align=True)
        row.operator("ww.bake_physics", icon="PHYSICS")
        row.operator("ww.clear_physics", text="", icon="X")
        status.draw(layout, armature, "Physics")
        preview = ops_animation.preview_of(armature)
        if preview is not None:
            box = layout.box()
            box.label(text="Preview, frames %d-%d" % tuple(preview["preview"]), icon="HIDE_OFF")
            box.operator("ww.keep_physics_preview", text="Keep: bake %d-%d" % (preview["start"], preview["end"]),
                         icon="CHECKMARK")
            box.operator("ww.discard_physics_preview", text="Discard", icon="X")
        if skeleton.imported_of(armature) is armature and modes.constraints(armature, (modes.CHAIN_GROUP,)):
            column = layout.column(heading="Chains")
            column.use_property_split = True
            column.use_property_decorate = False
            column.prop(armature, "ww_ui_chain_physics", text="Physics")
        draw_collider(layout, armature)
        draw_groups(layout, armature)


def draw_estimate(layout, armature):
    """Two quiet lines when the physics is not the game's: that it is estimated, and why."""
    from ..animation import physics_source
    if physics_source.source(armature)[0] != physics_source.ESTIMATED:
        return
    column = layout.column(align=True)
    column.active = False
    column.label(text="Estimated from the bones", icon="INFO")
    column.label(text=physics_source.why_estimated(armature), icon="BLANK1")


def draw_collider(layout, armature):
    """The editable body collider, in a closed section: Show Collider, then while there is one, Assign Bone, Reset
    and Remove."""
    from ..animation import physics_collider
    header, body = layout.panel("ww_physics_collider", default_closed=True)
    header.label(text="Collider")
    if body is None:
        return
    found = physics_collider.collider_object(armature)
    if found is None:
        body.operator("ww.show_collider", icon="MESH_DATA")
        note = body.row()
        note.active = False
        note.label(text="Now: the body meshes, split by bone", icon="INFO")
        return
    split_row(body, "Collider").label(text=found.name, icon="CHECKMARK")
    body.operator("ww.show_collider", text="Show", icon="HIDE_OFF")
    body.operator("ww.assign_collider_bone", icon="BONE_DATA")
    body.operator("ww.reset_collider", icon="FILE_REFRESH")
    remove_row(body, "ww.remove_collider", "Remove Collider")


def draw_groups(layout, armature):
    """The model's physics groups, in a closed section under Bake Physics."""
    from ..animation import physics_groups
    header, body = layout.panel("ww_physics_groups", default_closed=True)
    header.label(text="Physics Groups")
    if body is None:
        return
    rows = getattr(armature, physics_groups.LIST)
    if not rows:
        body.operator("ww.read_physics_groups", icon="FILE_REFRESH")
        return
    body.template_list("WW_UL_physics_groups", "", armature, physics_groups.LIST, armature,
                       physics_groups.ACTIVE, rows=4)
    index = getattr(armature, physics_groups.ACTIVE)
    if not 0 <= index < len(rows):
        return
    chosen = rows[index]
    body.label(text=chosen.name)
    column = body.column(align=True)
    column.use_property_split = True
    column.use_property_decorate = False
    column.active = chosen.use
    for name in physics_groups.FACTORS:
        column.prop(chosen, name)
    weight = "Estimated weight" if chosen.estimated else "Weight from the game"
    body.label(text="Weight from clip" if chosen.curve else "%s: %.2f" % (weight, chosen.alpha), icon="INFO")


# ---------------------------------------------------------------------- Blocks

class WW_PT_blocks(CharacterPanel, bpy.types.Panel):
    """One effect or one material change at a frame of the user's choosing, and the list of the character's blocks.
    Their timing is edited in the NLA editor, or here with Retime."""
    bl_label = "Blocks"
    header_icon = "NLA"
    game_icon = "SP_IconGuideAll"
    bl_order = 7

    def draw(self, context):
        from ..animation import effect_blocks, state_blocks
        armature = self.armature(context)
        layout = self.layout
        # The tiles first; the search beside each (one text button per row).
        row = layout.row(align=True)
        ops_catalog.browse_button(row, "effects", icon="PARTICLES")
        row.operator("ww.add_effect_block", text="", icon="VIEWZOOM")
        status.draw(layout, armature, "Block")
        row = layout.row(align=True)
        ops_catalog.browse_button(row, "states", icon="NLA")
        row.operator("ww.add_state_block", text="", icon="VIEWZOOM")
        ops_catalog.draw_line(layout, armature)
        ops_recipes.draw(layout, armature)
        effects = sorted(effect_blocks.registry(armature))
        states = sorted(state_blocks.registry(armature))
        if not (effects or states):
            return
        layout.separator(type="LINE")
        found = effect_blocks.registry(armature)
        clips = {}
        for block_id in effects:
            clip = found[block_id].get("clip")
            if clip:
                clips.setdefault(clip, []).append(block_id)
                continue
            self.effect_row(layout, block_id, block_id, found[block_id].get("visible", True))
        for clip, blocks in sorted(clips.items()):
            # A clip's effects as blocks: one closed section per clip, the clip's name left off each row.
            header, body = layout.panel("ww_blocks_clip_" + clip, default_closed=True)
            header.label(text="%s (%d)" % (clip, len(blocks)), icon="ACTION")
            if body is not None:
                for block_id in blocks:
                    self.effect_row(body, block_id, block_id[len(clip) + 1:] if block_id.startswith(clip + " ")
                                    else block_id, found[block_id].get("visible", True))
        for block_id in states:
            row = layout.row(align=True)
            row.label(text=block_id, icon="NLA")
            row.operator("ww.remove_state_block", text="", icon="X").block = block_id

    @staticmethod
    def effect_row(layout, block_id, label, visible=True):
        row = layout.row(align=True)
        row.label(text=label, icon="PARTICLES")
        row.operator("ww.effect_block_visible", text="", icon="HIDE_OFF" if visible else "HIDE_ON",
                     depress=not visible).block = block_id
        row.operator("ww.effect_block_look", text="", icon="SHADING_RENDERED").block = block_id
        row.operator("ww.select_effect_block", text="", icon="RESTRICT_SELECT_OFF").block = block_id
        row.operator("ww.retime_effect_block", text="", icon="TIME").block = block_id
        row.operator("ww.block_save", text="", icon="ASSET_MANAGER").block = block_id
        row.operator("ww.remove_effect_block", text="", icon="X").block = block_id


# ---------------------------------------------------------------------- Effect Tools

class WW_PT_effect_tools(CharacterPanel, bpy.types.Panel):
    """Afterimage, Trail and Dissolve on the character named at the top of Look, one closed section each."""
    bl_label = "Effect Tools"
    header_icon = "SHADERFX"
    game_icon = "SP_RoleBofang2"
    bl_order = 8
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        ops_catalog.browse_button(layout, "tools")
        header, body = layout.panel("ww_afterimage", default_closed=True)
        header.label(text="Afterimage")
        if body is not None:
            draw_afterimage(body, context)
        header, body = layout.panel("ww_curvetrail", default_closed=True)
        header.label(text="Trail")
        if body is not None:
            draw_trail(body, context)
        header, body = layout.panel("ww_dissolve", default_closed=True)
        header.label(text="Dissolve")
        if body is not None:
            dissolve_panel.draw(body, context)


def draw_afterimage(layout, context):
    """The Afterimage section: type, preset, the move or the schedule, Place and Remove."""
    scene = context.scene
    armature = character(context)
    column = layout.column()
    column.use_property_split = True
    column.use_property_decorate = False
    column.prop(scene, afterimage.TYPE_PROPERTY, text="Type")
    column.prop(scene, afterimage.PRESET_PROPERTY, text="Preset")
    column.prop(scene, afterimage.MOVE_PROPERTY, text="Move")
    move = getattr(scene, afterimage.MOVE_PROPERTY, "") or "CUSTOM"
    if move != "CUSTOM":
        column.prop(scene, afterimage.START_PROPERTY, text="Move Start")
        found = afterimage.moves_for(scene, armature, context).get(move)
        split_row(column, "Copies").label(
            text=afterimage.move_summary(found, scene.render.fps / scene.render.fps_base) if found
            else "not in this character's export", icon="NONE" if found else "ERROR")
        if found:
            split_row(column, "Copy Life").label(text=afterimage.move_life(
                found, scene.render.fps / scene.render.fps_base, getattr(scene, afterimage.TYPE_PROPERTY)))
    else:
        column.prop(scene, afterimage.SCHEDULE_PROPERTY, text="Schedule")
        in_range = getattr(scene, afterimage.SCHEDULE_PROPERTY) == "RANGE"
        if in_range:
            column.prop(scene, afterimage.START_PROPERTY, text="Start")
        column.prop(scene, afterimage.END_PROPERTY, text="End" if in_range else "Last Copy")
        if in_range:
            column.prop(scene, afterimage.EVERY_PROPERTY, text="Every N")
    lifetime = column.row()
    # Greyed for a type whose curves are inside its modifier.
    lifetime.enabled = afterimage.uses_lifetime(getattr(scene, afterimage.TYPE_PROPERTY, ""))
    lifetime.prop(scene, afterimage.LIFETIME_PROPERTY, text="Lifetime")
    column.prop(scene, afterimage.WEAPON_PROPERTY)
    # One button per row: at sidebar width two text buttons side by side are clipped.
    layout.operator("ww.place_afterimage", text="Place Afterimage", icon="GHOST_ENABLED")
    status.draw(layout, armature, "Afterimage")
    remove_row(layout, "ww.remove_afterimage", "Remove Afterimage")


def draw_trail(layout, context):
    """The Trail section: type, the socket, the move or Start / End, Lifetime, Place and Remove."""
    scene = context.scene
    armature = character(context)
    column = layout.column()
    column.use_property_split = True
    column.use_property_decorate = False
    column.prop(scene, curvetrail.TYPE_PROPERTY, text="Type")
    column.prop(scene, curvetrail.SOCKET_PROPERTY, text="Socket")
    socket = getattr(scene, curvetrail.SOCKET_PROPERTY)
    if socket == "BONE":
        if armature is not None and armature.type == "ARMATURE":
            column.prop_search(scene, curvetrail.BONE_PROPERTY, armature.data, "bones", text="Bone")
        else:
            column.prop(scene, curvetrail.BONE_PROPERTY, text="Bone")
    elif socket == "OBJECT":
        column.prop(scene, curvetrail.OBJECT_PROPERTY, text="Anchor")
    elif armature is not None and not curvetrail.has_skates(armature):
        split_row(column, "").label(text="no skate sockets on this character", icon="ERROR")
    column.prop(scene, curvetrail.MOVE_PROPERTY, text="Move")
    move = getattr(scene, curvetrail.MOVE_PROPERTY, "") or "CUSTOM"
    if move != "CUSTOM":
        column.prop(scene, curvetrail.MOVE_START_PROPERTY, text="Move Start")
        found = curvetrail.moves_for(scene, armature).get(move)
        split_row(column, "Emit").label(text=curvetrail.move_summary(scene, found) if found
                                        else "not in this character's export", icon="NONE" if found else "ERROR")
    else:
        column.prop(scene, curvetrail.START_PROPERTY, text="Start")
        column.prop(scene, curvetrail.END_PROPERTY, text="End")
    column.prop(scene, curvetrail.LIFETIME_PROPERTY, text="Lifetime")
    layout.operator("ww.place_trail", text="Place Trail", icon="CURVE_PATH")
    status.draw(layout, armature, "Trail")
    remove_row(layout, "ww.remove_trail", "Remove Trail")


# ---------------------------------------------------------------------- Clean Up

class WW_PT_cleanup(CharacterPanel, bpy.types.Panel):
    """Every removal in one place, except a block's own X in Blocks."""
    bl_label = "Clean Up"
    header_icon = "TRASH"
    game_icon = "SP_IconClean"
    bl_order = 9
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        armature = self.armature(context)
        layout = self.layout
        if skeleton.imported_of(armature) is armature:
            name = skeleton.character_of(armature)
            if rig_generate.existing(name) is not None or metarig.existing(name) is not None:
                remove_row(layout, "ww.remove_rig", "Remove Rig")
        remove_row(layout, "ww.remove_animation", "Remove Animation")
        remove_row(layout, "ww.remove_animation_effects", "Remove Clip Effects")
        layout.operator("ww.remove_effect_material_keys", text="Unkey Effects", icon="KEY_DEHLT")
        layout.separator(type="LINE")
        remove_row(layout, "ww.remove_character", "Remove Model")


# ---------------------------------------------------------------------- Scene (file-wide)

class WW_PT_scene(Panel, bpy.types.Panel):
    bl_label = "Scene"
    header_icon = "SCENE_DATA"
    game_icon = "SP_FuncIconPaizhao"
    bl_order = 10
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        from . import props
        layout = self.layout
        column = layout.column(heading="Viewport")
        column.use_property_split = True
        column.use_property_decorate = False
        if getattr(context.space_data, "type", None) == "VIEW_3D":
            column.prop(context.window_manager, props.COMPOSITOR)
        if props.effects_layer(context.scene) is not None:
            column.prop(context.scene, props.HIDE_EFFECTS, text="Hide Effects")
        if props.effect_collections(context.scene):
            column = layout.column(heading="Render")
            column.use_property_split = True
            column.use_property_decorate = False
            column.prop(context.scene, props.DRAFT, text="Draft (No Effects)")
        if placeholder.present() or getattr(context.scene, placeholder.HIDE_PROPERTY, False):
            column = layout.column(heading="Placeholders")
            column.use_property_split = True
            column.use_property_decorate = False
            column.prop(context.scene, placeholder.HIDE_PROPERTY, text="Hide")
        column = layout.column()
        column.use_property_split = True
        column.use_property_decorate = False
        column.prop(context.scene, texture_limit.PROPERTY, text="Limit")
        from ..shading import see_through
        if bpy.data.collections.get(see_through.PARTS) is not None:
            column.prop(context.scene, see_through.OPACITY, text="See-Through Opacity", slider=True)
        # The colours every character without its own takes (a character's own: the Look panel's Colors).
        header, body = layout.panel("ww_scene_colors", default_closed=False)
        header.label(text="Colors")
        if body is not None:
            body.use_property_split = True
            body.use_property_decorate = False
            from ..maps import map_charlight
            body.prop(context.scene, map_charlight.SWITCH, text="World")
            world = getattr(context.scene, map_charlight.SWITCH, False)
            body.prop(context.scene, "ww_ui_scene_color_ambient", text="Ambient")
            rest = body.column()
            rest.enabled = not world
            for color, label in (("shadow", "Shadow"), ("light", "Light"), ("rim", "Rim")):
                rest.prop(context.scene, "ww_ui_scene_color_" + color, text=label)
            if world:
                body.prop(context.scene, map_charlight.FOLLOW, text="Follow the Sun")
                draw_world_note(body, context.scene)
        layout.operator("ww.update_scene_dependencies", text="Update Scene", icon="FILE_REFRESH")
        layout.operator("ww.refresh_materials")


# ---------------------------------------------------------------------- Updates

class WW_PT_updates(Panel, bpy.types.Panel):
    bl_label = "Updates"
    header_icon = "FILE_REFRESH"
    bl_order = 20                       # last, below the vehicle, map and mech panels
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        ops_update.draw(self.layout, context)


# ---------------------------------------------------------------------- Paths, in the Preferences

def draw_paths(layout, context):
    """The paths as the add-on resolves them, with the export folder's button and Reset Paths: drawn in the add-on's
    Preferences under the path fields."""
    addon_prefs = prefs.get(context)
    if addon_prefs is None:
        return
    shader = paths.to_path(prefs.blend_choice(package.SHADER, context))
    compendium = paths.to_path(prefs.blend_choice(package.COMPENDIUM, context))
    export_root = parts_list.export_root(context.scene, addon_prefs.export_root_override)
    for label, path, empty in (("Shader", shader, "asked on first run"),
                               ("Effects", compendium, "asked on first run"),
                               ("World", paths.to_path(prefs.blend_choice(package.WORLD, context)), "not found")):
        split_row(layout, label).label(text=paths.display(path, empty),
                                       icon="NONE" if path and path.is_file() else "ERROR")
    shown = paths.display(export_root, "not detected")
    if export_root is not None and paths.to_path(addon_prefs.export_root_override):
        shown += "  (override)"
    row = split_row(layout, "Export")
    row.label(text=shown, icon="NONE" if export_root else "ERROR")
    row.operator("ww.pick_export_folder", text="", icon="FILEBROWSER")
    layout.operator("ww.reset_paths", icon="X")


PANELS = (WW_PT_import, WW_PT_look, WW_PT_rig, WW_PT_weapon, WW_PT_animation, WW_PT_face, WW_PT_physics,
          WW_PT_blocks, WW_PT_effect_tools, WW_PT_cleanup, WW_PT_scene, WW_PT_updates)


def _effect_ages():
    from ..effects import effect_keys
    return effect_keys.CHOICES


def register():
    # Per scene, off by default; Run Setup carries it to WW_Scene.
    bpy.types.Scene.ww_import_related = BoolProperty(
        name="Import Blueprint Meshes",
        description="Run Setup also places the blueprint's attachments (weapons, props, tails), and "
                    "Import Animation also places the clip's notify effects. Buff effects come with "
                    "the State list either way. Off: the model alone, the clip alone",
        default=False,
    )
    # Per scene, off by default; needs Import Blueprint Meshes.
    bpy.types.Scene.ww_import_kpose = BoolProperty(
        name="Import display-pose (Kpose) effects",
        description="Also place a monster blueprint's display-pose (Kpose) effects -- the permanent "
                    "effects of its showcase pose, such as the boss's black holes and floor -- from the "
                    "attachments file's kposeEffects. Not part of a fight",
        default=False,
    )
    bpy.types.Scene.ww_animate_materials = BoolProperty(
        name="Animate effect materials",
        description="Key the effects' particle colour and dynamic parameters over each "
                    "particle's life (more keys for playback to read). Off: one value per input, at "
                    "the age chosen below; a sprite's colour is keyed over its life either way",
        default=False,
    )
    bpy.types.Scene.ww_merge_particles = BoolProperty(
        name="Merge particles",
        description="Place a mesh emitter's particles as one object (each vertex carries its particle's matrix and "
                    "inputs) instead of one object per particle: the same picture, much faster playback. A "
                    "renderer whose particles cannot be merged exactly stays one object per particle (the report "
                    "says why)",
        default=True,
    )
    bpy.types.Scene.ww_particle_streams = EnumProperty(
        name="Particle streams",
        description="How a stream of particles is placed. Spawner: one object per emitter that draws the whole "
                    "stream, much cheaper to play back; an emitter that cannot be read stays one object per particle "
                    "(the report says why). Objects: one object per particle for every emitter, except the few "
                    "emitters that always had a spawner",
        items=[("SPAWNER", "Spawner", "One object per emitter"),
               ("OBJECTS", "Objects", "One object per particle")],
        default="SPAWNER",
    )
    bpy.types.Scene.ww_material_age = EnumProperty(
        name="Effect material age",
        description="The particle age whose values the effect materials get when they are not animated, and the "
                    "value Unkey Effects leaves",
        items=[(value, name, tip) for value, name, tip in _effect_ages()],
        default="SPAWN",
    )
    # The default is **not a game value**: a cue's decal has no time line, so this is a chosen age.
    bpy.types.Scene.ww_decal_age = FloatProperty(
        name="Decal age",
        description="The age a gameplay cue's decal is shown at (its curves are read at this "
                    "time). A notify's decal ages with the scene from its spawn frame",
        default=0.4663, min=0.0, soft_max=10.0, precision=4, step=1, unit="TIME_ABSOLUTE",
    )
    setattr(bpy.types.Scene, effect_fog.ENABLE_PROPERTY, BoolProperty(
        name="Effect Fog",
        description="Fog the placed blended effects with the skill's effect fog (its post-process DataAsset, "
                    "filled in when its effect is placed or picked): GN_ES_VertexFog last on each and UseVertexFog "
                    "on in their materials. Opaque and alpha-tested effects are left alone",
        default=False,
        update=lambda self, context: effect_fog.checkbox_changed(self, context),
    ))
    # The Afterimage section's settings (their menus read data/afterimage_types.json and the master rows).
    afterimage.register_properties()
    # The Trail section's settings (its menus read the character's export).
    curvetrail.register_properties()
    # The Dissolve section's settings (its Look menu reads the export's dissolve controllers).
    dissolve_panel.register_properties()
    for cls in PANELS:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(PANELS):
        bpy.utils.unregister_class(cls)
    for name in ops_setup.EFFECT_FIELDS:
        delattr(bpy.types.Scene, name)
    afterimage.unregister_properties()
    curvetrail.unregister_properties()
    dissolve_panel.unregister_properties()
