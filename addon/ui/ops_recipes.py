"""Recipes and the library of saved blocks, in the Blocks panel.

* As in Game (State)…: a buff's controllers and effect cues as blocks from a frame (`recipes.state`).
* Starter Look: the character as a plain import shows it (`recipes.starter`).
* Save Preset… / Apply Preset…: the character's blocks, and the scene's colours and light when asked, as a file in the
  library's folder (`recipes.save_preset`, `recipes.apply_preset`).
* A recipe's row removes the recipe with every block it made.
* A block row's library button saves it to the library (`block_library.save`); Browse Saved Blocks… opens the saved
  blocks as tiles, and a click adds one to the selected character at a frame and socket (`block_library.add`).
"""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from ..animation import recipes
from ..library import asset_library, block_library
from ..states import state_list

SHELF = "VIEW3D_AST_ww_saved_blocks"
_ids = {"ids": None}
_clicked = {"file": None, "time": 0.0}
_items = {}                 # a dynamic enum's items stay referenced while Blender shows them


def character(context=None):
    return state_list.chosen(context)


def report_lines(operator, lines, fallback):
    text = "; ".join(line for line in lines if line)[:900] or fallback
    operator.report({"INFO"}, text)
    for line in lines:
        print("WW Recipes: " + line)


# ---------------------------------------------------------------------- recipes

def buff_items(self, context):
    armature = character(context)
    items = recipes.buff_items(armature) if armature is not None else []
    _items["buffs"] = [(key, label[:60], description[:200]) for key, label, description in items] or \
        [("", "No buffs", "The character's cues file lists no buff")]
    return _items["buffs"]


class WW_OT_recipe_state(bpy.types.Operator):
    """Add a buff as the game plays it: its material changes as state blocks and its effects as effect blocks, from a frame of your choosing, which you then retime or remove one by one"""
    bl_idname = "ww.recipe_state"
    bl_label = "As in Game (State)"
    bl_options = {"REGISTER", "UNDO"}

    buff: EnumProperty(name="Buff", items=buff_items)
    start: IntProperty(name="Start", description="The frame the buff starts on")
    hold: FloatProperty(name="Hold", default=2.0, min=0.0, unit="TIME_ABSOLUTE",
                        description="How long its material changes hold before their end phase, in seconds")
    to_end: BoolProperty(name="Hold to the End", default=False,
                         description="Hold it to the scene's last frame instead")
    replace: BoolProperty(name="Replace", default=True,
                          description="Replace the blocks an earlier run of this buff made. Off: add a second set")

    @classmethod
    def poll(cls, context):
        if character(context) is None:
            cls.poll_message_set("Select a character, or any part of one")
            return False
        return True

    def invoke(self, context, event):
        self.start = context.scene.frame_current
        return context.window_manager.invoke_props_dialog(self, width=360)

    def execute(self, context):
        armature = character(context)
        if not self.buff:
            self.report({"WARNING"}, "The character has no buff to add")
            return {"CANCELLED"}
        hold = self.hold
        if self.to_end:
            rate = context.scene.render.fps / (context.scene.render.fps_base or 1.0)
            hold = max(0.0, (context.scene.frame_end - self.start) / rate)
        lines = []
        made = recipes.state(armature, self.buff, float(self.start), hold, lines, replace=self.replace)
        if made is None:
            self.report({"WARNING"}, "; ".join(lines[-3:]) or "nothing placed")
            return {"CANCELLED"}
        report_lines(self, lines[-4:], made)
        return {"FINISHED"}


class WW_OT_recipe_starter(bpy.types.Operator):
    """Show the character as a plain import does: no look, buff, mode or variant, the blueprint parts at their own visibility and the weapon drawn on its socket. Blocks stay"""
    bl_idname = "ww.recipe_starter"
    bl_label = "Starter Look"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if character(context) is None:
            cls.poll_message_set("Select a character, or any part of one")
            return False
        return True

    def execute(self, context):
        lines = []
        recipes.starter(character(context), lines)
        report_lines(self, lines[-4:], "Starter look shown")
        return {"FINISHED"}


class WW_OT_recipe_remove(bpy.types.Operator):
    """Remove the recipe with every block it made (a clip's: Remove Clip Effects)"""
    bl_idname = "ww.recipe_remove"
    bl_label = "Remove Recipe"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    recipe: StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    def invoke(self, context, event):
        row = recipes.registry(character(context)).get(self.recipe) or {}
        return context.window_manager.invoke_confirm(
            self, event, title="Remove Recipe",
            message="This removes %s and the %d block(s) it made." % (
                row.get("label") or self.recipe, len(row.get("effects") or []) + len(row.get("states") or [])),
            confirm_text="Remove", icon="WARNING")

    def execute(self, context):
        lines = []
        recipes.remove(character(context), self.recipe, lines)
        report_lines(self, lines[-3:], "removed")
        return {"FINISHED"}


# ---------------------------------------------------------------------- presets

def preset_items(self, context):
    files = recipes.preset_files()
    _items["presets"] = [(str(p), p.stem, "Preset file %s" % p.name) for p in files] or         [("", "No presets", "Save a preset first")]
    return _items["presets"]


class WW_OT_preset_save(bpy.types.Operator):
    """Save the selected character's blocks, and the scene's colours and light when chosen, as a preset to apply later"""
    bl_idname = "ww.preset_save"
    bl_label = "Save Preset"

    name: StringProperty(name="Name", default="My preset")
    blocks: BoolProperty(name="Blocks", default=True, description="The character's effect and state blocks")
    scene: BoolProperty(name="Scene Colors and Light", default=False,
                        description="The scene's colours and the light's direction")

    @classmethod
    def poll(cls, context):
        if character(context) is None:
            cls.poll_message_set("Select a character, or any part of one")
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=320)

    def execute(self, context):
        path = recipes.save_preset(character(context), self.name, with_blocks=self.blocks, with_scene=self.scene)
        if path is None:
            self.report({"WARNING"}, "Nothing to save: no blocks, and the scene was not chosen")
            return {"CANCELLED"}
        self.report({"INFO"}, "Preset %s saved (%s)" % (self.name, path.name))
        return {"FINISHED"}


class WW_OT_preset_apply(bpy.types.Operator):
    """Apply a saved preset: its blocks on the selected character from a frame of your choosing, and its scene colours and light"""
    bl_idname = "ww.preset_apply"
    bl_label = "Apply Preset"
    bl_options = {"REGISTER", "UNDO"}

    preset: EnumProperty(name="Preset", items=preset_items)
    start: IntProperty(name="Start", description="The frame its first block starts on")
    replace: BoolProperty(name="Replace", default=True,
                          description="Replace the blocks an earlier run of this preset made. Off: add a second set")

    @classmethod
    def poll(cls, context):
        if character(context) is None:
            cls.poll_message_set("Select a character, or any part of one")
            return False
        if not recipes.preset_files():
            cls.poll_message_set("No preset saved yet")
            return False
        return True

    def invoke(self, context, event):
        self.start = context.scene.frame_current
        return context.window_manager.invoke_props_dialog(self, width=360)

    def execute(self, context):
        if not self.preset:
            return {"CANCELLED"}
        lines = []
        made = recipes.apply_preset(character(context), self.preset, float(self.start), lines, replace=self.replace)
        report_lines(self, lines[-4:], made or "applied")
        return {"FINISHED"}


# ---------------------------------------------------------------------- the library of saved blocks

def forget_ids():
    _ids["ids"] = None


class VIEW3D_AST_ww_saved_blocks(bpy.types.AssetShelf):
    bl_idname = SHELF
    bl_space_type = "VIEW_3D"
    bl_activate_operator = "WW_OT_saved_block_activate"
    bl_default_preview_size = 96
    bl_options = {"STORE_ENABLED_CATALOGS_IN_PREFERENCES", "NO_ASSET_DRAG"}

    @classmethod
    def poll(cls, context):
        region = getattr(context, "region", None)
        if region is not None and region.type.startswith("ASSET_SHELF"):
            return False            # pop-over only
        return asset_library.registered() is not None

    @classmethod
    def asset_poll(cls, asset):
        if _ids["ids"] is None:
            _ids["ids"] = frozenset(block_library.catalog_ids())
        return asset.metadata.catalog_id in _ids["ids"]


class WW_OT_saved_blocks_browse(bpy.types.Operator):
    """Pick a saved block as a tile: a click adds it to the selected character at a frame and on a bone of your choosing"""
    bl_idname = "ww.saved_blocks_browse"
    bl_label = "Browse Saved Blocks"

    @classmethod
    def poll(cls, context):
        if getattr(context.space_data, "type", None) != "VIEW_3D":
            cls.poll_message_set("Works in a 3D viewport's sidebar")
            return False
        if not block_library.saved():
            cls.poll_message_set("No block saved yet: a block row's library button saves it")
            return False
        return True

    def execute(self, context):
        from ..core import prefs
        if asset_library.registered() is None:
            asset_library.register_library()
            prefs.save()
        forget_ids()
        if context.window is None or bpy.app.background:
            return {"FINISHED"}
        bpy.ops.wm.call_asset_shelf_popover("INVOKE_DEFAULT", name=SHELF)
        return {"FINISHED"}


def file_of(relative_identifier):
    """The saved block's file name from an asset's identifier (`blocks/<file>.blend/Collection/<name>`)."""
    parts = str(relative_identifier).replace("\\", "/").split("/")
    return next((p for p in parts if p.lower().endswith(".blend")), "")


class WW_OT_saved_block_activate(bpy.types.Operator):
    """Add this saved block to the selected character"""
    bl_idname = "ww.saved_block_activate"
    bl_label = "Add"
    bl_options = {"INTERNAL"}

    asset_library_type: EnumProperty(items=[(k, k.title(), "") for k in ("ALL", "LOCAL", "ESSENTIALS",
                                                                          "ONLINE_ESSENTIALS", "CUSTOM")],
                                     default="CUSTOM", options={"HIDDEN", "SKIP_SAVE"})
    asset_library_identifier: StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    relative_asset_identifier: StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    RELEASE_WAIT = 0.4
    TWICE = 1.0

    def execute(self, context):
        import time
        self.file = file_of(self.relative_asset_identifier)
        if not self.file:
            self.report({"WARNING"}, "Not a saved block; open the shelf again")
            return {"CANCELLED"}
        if context.window is None or bpy.app.background:
            return bpy.ops.ww.saved_block_add("EXEC_DEFAULT", file=self.file)
        now = time.perf_counter()
        if _clicked["file"] == self.file and now - _clicked["time"] < self.TWICE:
            return {"CANCELLED"}            # the shelf may call twice for one click
        _clicked.update(file=self.file, time=now)
        self.started = now
        wm = context.window_manager
        self.timer = wm.event_timer_add(0.05, window=context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        import time
        released = event.type == "LEFTMOUSE" and event.value == "RELEASE"
        waited = event.type == "TIMER" and time.perf_counter() - self.started > self.RELEASE_WAIT
        if not (released or waited):
            return {"PASS_THROUGH"} if event.type in ("TIMER", "MOUSEMOVE", "INBETWEEN_MOUSEMOVE") \
                else {"RUNNING_MODAL"}
        context.window_manager.event_timer_remove(self.timer)
        result = bpy.ops.ww.saved_block_add("INVOKE_DEFAULT", file=self.file)
        # This operator ends here, whatever the dialog returned: still running, it would open the dialog again at the
        # next mouse release (the dialog's own OK).
        return {"CANCELLED"} if "CANCELLED" in result else {"FINISHED"}


class WW_OT_saved_block_add(bpy.types.Operator):
    """Add a saved block to the selected character: its objects, materials, timing and controls as saved, on the bone you choose, from the frame you choose"""
    bl_idname = "ww.saved_block_add"
    bl_label = "Add Saved Block"
    bl_options = {"REGISTER", "UNDO"}

    file: StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    start: IntProperty(name="Start", description="The frame the block starts on")
    socket: StringProperty(name="Bone", description="The bone it sits on. Empty: the bone it was saved on, when the "
                                                    "character has it, else the character's origin")

    @classmethod
    def poll(cls, context):
        if character(context) is None:
            cls.poll_message_set("Select a character, or any part of one")
            return False
        return True

    def invoke(self, context, event):
        self.start = context.scene.frame_current
        return context.window_manager.invoke_props_dialog(self, width=360)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "start")
        armature = character(context)
        if armature is not None:
            layout.prop_search(self, "socket", armature.data, "bones")

    def execute(self, context):
        lines = []
        made = block_library.add(character(context), self.file, float(self.start), self.socket or None, lines)
        if made is None:
            self.report({"WARNING"}, "; ".join(lines) or "not added")
            return {"CANCELLED"}
        report_lines(self, lines, made)
        return {"FINISHED"}


class WW_OT_block_save(bpy.types.Operator):
    """Save this effect block to the library with its textures, values, timing and controls, so you can add it to any character"""
    bl_idname = "ww.block_save"
    bl_label = "Save Block to Library"

    block: StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    name: StringProperty(name="Name")

    def invoke(self, context, event):
        self.name = self.block
        return context.window_manager.invoke_props_dialog(self, width=320)

    def execute(self, context):
        from ..core import prefs
        if asset_library.registered() is None:
            asset_library.register_library()
            prefs.save()
        lines = []
        path = block_library.save(character(context), self.block, self.name or self.block, lines)
        forget_ids()
        if path is None:
            self.report({"WARNING"}, "; ".join(lines) or "not saved")
            return {"CANCELLED"}
        report_lines(self, lines, "saved")
        return {"FINISHED"}


# ---------------------------------------------------------------------- the panel's part

def draw(layout, armature):
    """The Blocks panel's recipes and library rows."""
    row = layout.row(align=True)
    row.operator("ww.saved_blocks_browse", text="Browse Saved Blocks…", icon="ASSET_MANAGER")
    header, body = layout.panel("ww_recipes", default_closed=True)
    header.label(text="Recipes")
    if body is None:
        return
    column = body.column(align=True)
    column.operator("ww.recipe_state", text="As in Game (State)…", icon="NLA")
    column.operator("ww.recipe_starter", icon="LOOP_BACK")
    row = column.row(align=True)
    row.operator("ww.preset_save", text="Save Preset…", icon="FILE_TICK")
    row.operator("ww.preset_apply", text="Apply Preset…", icon="IMPORT")
    found = recipes.registry(armature)
    for recipe_id, row_data in sorted(found.items()):
        if row_data.get("kind") == recipes.STARTER:
            continue
        line = body.row(align=True)
        count = len(row_data.get("effects") or []) + len(row_data.get("states") or [])
        line.label(text="%s (%d)" % (row_data.get("label") or recipe_id, count), icon="PRESET")
        line.operator("ww.recipe_remove", text="", icon="X").recipe = recipe_id


CLASSES = (WW_OT_recipe_state, WW_OT_recipe_starter, WW_OT_recipe_remove, WW_OT_preset_save, WW_OT_preset_apply,
           VIEW3D_AST_ww_saved_blocks, WW_OT_saved_blocks_browse, WW_OT_saved_block_activate, WW_OT_saved_block_add,
           WW_OT_block_save)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
