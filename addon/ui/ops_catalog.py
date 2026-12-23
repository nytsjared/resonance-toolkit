"""The block catalog's shelves: Browse Effects, Browse States, Browse Expressions and Browse Tool Types open the
selected character's tiles as a pop-over (`library/block_catalog.py` builds them on first use and when the export
changes); a click adds the tile's entry to that character.

The click works as the model shelf's does: the shelf calls `WW_OT_catalog_activate` on the mouse press, which waits
for the release (so the release never confirms the dialog that opens under the pointer), then runs the entry's own
operator -- Add Effect Block's or Add State Block's dialog (the frame and the socket), the State list's pick, the
expression, or the tool type's choice. A tile of another character asks for that character to be selected.

Each shelf shows one view: the chosen character's catalogs of its kind, filtered by catalog id (cheap per hover,
as the model shelf measured). The shelves are pop-overs only; the viewport's shelf strip stays the model shelf's.
"""

import bpy
from bpy.props import EnumProperty, StringProperty

from ..library import asset_library, block_catalog
from ..states import state_list
from . import status

SHELF_IDS = {kind: "VIEW3D_AST_ww_catalog_" + kind for kind in block_catalog.KIND_LABELS}
BROWSE_LABELS = {block_catalog.EFFECTS: "Browse Effects…", block_catalog.STATES: "Browse States…",
                 block_catalog.EXPRESSIONS: "Browse Expressions…", block_catalog.TOOLS: "Browse Tool Types…"}
_view = {"owners": (), "ids": {}}
_clicked = {"key": None, "time": 0.0}


def character(context=None):
    return state_list.chosen(context)


# ---------------------------------------------------------------------- the view

def set_view(owners):
    _view["owners"] = tuple(o for o in owners if o)
    _view["ids"] = {}


def forget_view(*_args):
    """The filters are worked out again at the next hover (a rebuild, the Hide Placeholders switch)."""
    _view["ids"] = {}
    for window in getattr(bpy.context.window_manager, "windows", ()):
        for area in window.screen.areas:
            area.tag_redraw()


@bpy.app.handlers.persistent
def forget_on_load(*_args):
    set_view(())


def ids_for(kind):
    found = _view["ids"].get(kind)
    if found is None:
        hide = block_catalog.placeholders_hidden(bpy.context.scene)
        found = frozenset(block_catalog.view_ids(_view["owners"], kind, hide))
        _view["ids"][kind] = found
    return found


class CatalogShelf:
    bl_space_type = "VIEW_3D"
    bl_activate_operator = "WW_OT_catalog_activate"
    bl_default_preview_size = 96
    bl_options = {"STORE_ENABLED_CATALOGS_IN_PREFERENCES", "NO_ASSET_DRAG"}
    kind = block_catalog.EFFECTS

    @classmethod
    def poll(cls, context):
        region = getattr(context, "region", None)
        if region is not None and region.type.startswith("ASSET_SHELF"):
            return False            # pop-over only: the strip stays the model shelf's
        return asset_library.registered() is not None

    @classmethod
    def asset_poll(cls, asset):
        return asset.metadata.catalog_id in ids_for(cls.kind)


class VIEW3D_AST_ww_catalog_effects(CatalogShelf, bpy.types.AssetShelf):
    bl_idname = SHELF_IDS[block_catalog.EFFECTS]
    kind = block_catalog.EFFECTS


class VIEW3D_AST_ww_catalog_states(CatalogShelf, bpy.types.AssetShelf):
    bl_idname = SHELF_IDS[block_catalog.STATES]
    kind = block_catalog.STATES


class VIEW3D_AST_ww_catalog_expressions(CatalogShelf, bpy.types.AssetShelf):
    bl_idname = SHELF_IDS[block_catalog.EXPRESSIONS]
    kind = block_catalog.EXPRESSIONS


class VIEW3D_AST_ww_catalog_tools(CatalogShelf, bpy.types.AssetShelf):
    bl_idname = SHELF_IDS[block_catalog.TOOLS]
    kind = block_catalog.TOOLS


# ---------------------------------------------------------------------- opening a shelf

def refresh_library(context):
    """Blender re-reads the library's files, so a file written after the shelves first listed it shows. Returns
    whether a refresh ran."""
    try:
        if bpy.ops.asset.library_refresh.poll():
            bpy.ops.asset.library_refresh()
            return True
    except (RuntimeError, TypeError):
        pass
    # From the sidebar the operator has no library to refresh: the workspace names one ("All Libraries", as the
    # shelves' pop-overs open on).
    try:
        with context.temp_override(asset_library_reference=context.workspace):
            if bpy.ops.asset.library_refresh.poll():
                bpy.ops.asset.library_refresh()
                return True
    except (RuntimeError, TypeError, AttributeError):
        pass
    # Writing the library's path again (the same value) makes Blender read the library anew, as an edit of the path
    # in the Preferences does.
    entry = asset_library.registered()
    if entry is not None:
        try:
            entry.path = str(entry.path)
            print("WW Catalog: library path written again")
            return True
        except (RuntimeError, TypeError, AttributeError):
            pass
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type != "VIEW_3D":
                continue
            for region in area.regions:
                if not region.type.startswith("ASSET_SHELF"):
                    continue
                try:
                    with context.temp_override(window=window, area=area, region=region):
                        if bpy.ops.asset.library_refresh.poll():
                            bpy.ops.asset.library_refresh()
                            return True
                except (RuntimeError, TypeError):
                    continue
    return False


def ensure(context, kind, armature):
    """The catalogs a shelf of `kind` shows, built when missing or stale: (owners, rebuilt, lines)."""
    from ..core import prefs
    owners, rebuilt, lines = [], False, []
    if armature is not None:
        name = status.character_name(armature)
        with status.busy(context, name, "Reading the catalog of") as progress:
            def on_step(label, fraction):
                if progress is not None:
                    progress.step(label, fraction)
            owner, made = block_catalog.ensure_character(armature, on_step)
        if owner is None:
            lines.append("%s's export folder is not found, so its catalog cannot be read" % name)
        else:
            owners.append(owner)
            rebuilt |= made
            if made:
                lines.append("%s's catalog: %s" % (name, block_catalog.describe(owner)))
    if kind == block_catalog.TOOLS:
        rebuilt |= block_catalog.ensure_other(prefs.current_export_root())
        owners.append(block_catalog.OTHER_OWNER)
    return owners, rebuilt, lines


class WW_OT_catalog_browse(bpy.types.Operator):
    """Pick from the selected character's tiles: a click adds the entry to the character (read from the export the first time, and again after it changes)"""
    bl_idname = "ww.catalog_browse"
    bl_label = "Browse"

    kind: EnumProperty(items=[(k, label, "") for k, label in block_catalog.KIND_LABELS.items()],
                       options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def description(cls, context, properties):
        return {block_catalog.EFFECTS: "Pick one of the selected character's effects as a tile: a click places it "
                                       "as a block at the current frame",
                block_catalog.STATES: "Pick one of the selected character's looks, controllers or buffs as a tile: a "
                                      "click shows it; a Timed tile adds it as a state block",
                block_catalog.EXPRESSIONS: "Pick one of the game's expressions as a tile: a click holds it on the "
                                           "selected character's face",
                block_catalog.TOOLS: "Pick an afterimage type, a trail type or a dissolve look as a tile: a click "
                                     "chooses it in Effect Tools"}.get(properties.kind, cls.__doc__)

    @classmethod
    def poll(cls, context):
        if getattr(context.space_data, "type", None) != "VIEW_3D":
            cls.poll_message_set("Works in a 3D viewport's sidebar")
            return False
        if character(context) is None:
            cls.poll_message_set("Select a character, or any part of one")
            return False
        return True

    def execute(self, context):
        from ..core import prefs
        armature = character(context)
        if asset_library.registered() is None:
            asset_library.register_library()
            prefs.save()
            self.report({"INFO"}, 'Added the "%s" asset library to the Preferences' % asset_library.LIBRARY_NAME)
        owners, rebuilt, lines = ensure(context, self.kind, armature)
        if not owners:
            self.report({"WARNING"}, "; ".join(lines) or "nothing to show")
            return {"CANCELLED"}
        for line in lines:
            print("WW Catalog: " + line)
        if rebuilt and context.window is not None:
            refreshed = refresh_library(context)
            print("WW Catalog: library refresh %s" % ("ran" if refreshed else "could not run"))
            lines.append("if the tiles are missing, press the refresh arrows at the top of the pop-over")
        set_view(owners)
        if lines:
            self.report({"INFO"}, "; ".join(lines))
        if context.window is None or bpy.app.background:
            return {"FINISHED"}
        bpy.ops.wm.call_asset_shelf_popover("INVOKE_DEFAULT", name=SHELF_IDS[self.kind])
        return {"FINISHED"}


# ---------------------------------------------------------------------- the click

def owner_name(owner):
    return (block_catalog.built(owner) or {}).get("name") or owner.partition(":")[2].rsplit("/", 1)[-1]


def choose_tool(context, entry):
    """A tool tile: its type (and look) chosen in the Effect Tools section. Returns the report line."""
    from ..effects import afterimage, curvetrail, dissolve_panel
    scene = context.scene
    tool, _sep, rest = entry.partition("|")
    try:
        if tool == "afterimage":
            setattr(scene, afterimage.TYPE_PROPERTY, rest)
            return "Afterimage type chosen: Effect Tools > Afterimage"
        if tool == "trail":
            setattr(scene, curvetrail.TYPE_PROPERTY, rest)
            return "Trail type chosen: Effect Tools > Trail"
        if tool == "dissolve":
            kind, _sep, look = rest.partition("|")
            setattr(scene, dissolve_panel.TYPE_PROPERTY, kind)
            setattr(scene, dissolve_panel.LOOK_PROPERTY, look)
            return "Dissolve look chosen: Effect Tools > Dissolve"
    except TypeError:
        return None
    return None


def act(context, key, name, operator):
    """Run the entry's own operator for catalog key `key` (the tile `name`)."""
    owner, kind, entry = block_catalog.split_key(key)
    armature = character(context)
    if owner != block_catalog.OTHER_OWNER and block_catalog.owner_of(armature) != owner:
        operator.report({"WARNING"}, "%s is %s's: select %s first" % (name, owner_name(owner), owner_name(owner)))
        return {"CANCELLED"}
    if kind == block_catalog.EFFECT:
        return bpy.ops.ww.add_effect_block("INVOKE_DEFAULT", system=entry)
    if kind == block_catalog.PLACEHOLDER:
        return bpy.ops.ww.catalog_add_anyway("INVOKE_DEFAULT", system=entry, name=name)
    if kind == block_catalog.STATE:
        return bpy.ops.ww.state(state=entry)
    if kind == block_catalog.STATE_BLOCK:
        return bpy.ops.ww.add_state_block("INVOKE_DEFAULT", controller=entry)
    if kind == block_catalog.EXPRESSION:
        return bpy.ops.ww.face_preset(preset=entry)
    if kind == block_catalog.TOOL:
        line = choose_tool(context, entry)
        operator.report({"INFO"} if line else {"WARNING"}, line or "%s is not offered any more" % name)
        return {"FINISHED"} if line else {"CANCELLED"}
    operator.report({"WARNING"}, "%s: unknown tile; open the shelf again" % name)
    return {"CANCELLED"}


class WW_OT_catalog_activate(bpy.types.Operator):
    """Add this to the selected character"""
    bl_idname = "ww.catalog_activate"
    bl_label = "Add"
    bl_options = {"INTERNAL"}

    asset_library_type: EnumProperty(items=[(k, k.title(), "") for k in ("ALL", "LOCAL", "ESSENTIALS",
                                                                          "ONLINE_ESSENTIALS", "CUSTOM")],
                                     default="CUSTOM", options={"HIDDEN", "SKIP_SAVE"})
    asset_library_identifier: StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    relative_asset_identifier: StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    RELEASE_WAIT = 0.4
    TWICE = 1.0             # s: a second call for the same tile within this is the same click

    def execute(self, context):
        file_name, name = asset_library.asset_reference(self.relative_asset_identifier)
        key = block_catalog.entry_of(file_name, name)
        if not key:
            self.report({"WARNING"}, "%s is not in the catalog's list; open the shelf again" % (name or "?"))
            return {"CANCELLED"}
        self.key, self.asset_name = key, name
        if context.window is None or bpy.app.background:
            return act(context, key, name, self)
        # The shelf can call this twice for one click; the second call within a moment does nothing, so only one
        # dialog opens.
        import time
        now = time.perf_counter()
        if _clicked["key"] == key and now - _clicked["time"] < self.TWICE:
            return {"CANCELLED"}
        _clicked.update(key=key, time=now)
        # Called on the mouse press: the dialog opens after the release (see the module's docstring).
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
        result = act(context, self.key, self.asset_name, self)
        return {"FINISHED"} if "CANCELLED" not in result else {"CANCELLED"}


class WW_OT_catalog_add_anyway(bpy.types.Operator):
    """Place an effect whose shader is not recreated yet, as a flat stand-in where and when the game shows it"""
    bl_idname = "ww.catalog_add_anyway"
    bl_label = "Add Anyway"
    bl_options = {"INTERNAL"}

    system: StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    name: StringProperty(options={"HIDDEN", "SKIP_SAVE"})

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(
            self, width=420, title="%s is not recreated yet" % self.name.replace(block_catalog.PLACEHOLDER_MARK, ""),
            confirm_text="Add Anyway")

    def draw(self, context):
        column = self.layout.column(align=True)
        reason = (block_catalog.reasons() or {}).get(self.system)
        if reason:
            column.label(text=reason[:1].upper() + reason[1:] + ".")
        column.label(text="Add Anyway places it as a flat magenta stand-in,")
        column.label(text="where and when the game shows it.")
        column.label(text="Scene > Hide Placeholders makes such stand-ins invisible.")

    def execute(self, context):
        bpy.ops.ww.add_effect_block("INVOKE_DEFAULT", system=self.system)
        return {"FINISHED"}             # the dialog it opens runs on its own


# ---------------------------------------------------------------------- the panels' buttons

def browse_button(layout, kind, text=None, icon="IMAGE_DATA"):
    layout.operator("ww.catalog_browse", text=BROWSE_LABELS[kind] if text is None else text, icon=icon).kind = kind


def draw_line(layout, armature):
    """The catalog's counts under the Blocks panel's buttons, once read."""
    owner = block_catalog.owner_of(armature) if armature is not None else None
    if owner is not None and block_catalog.built(owner):
        layout.label(text=block_catalog.describe(owner), icon="ASSET_MANAGER")


CLASSES = (VIEW3D_AST_ww_catalog_effects, VIEW3D_AST_ww_catalog_states, VIEW3D_AST_ww_catalog_expressions,
           VIEW3D_AST_ww_catalog_tools, WW_OT_catalog_browse, WW_OT_catalog_activate, WW_OT_catalog_add_anyway)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    if forget_on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(forget_on_load)


def unregister():
    if forget_on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(forget_on_load)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
