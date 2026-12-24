"""The add-on's own updates: Check for Updates, Update, What's New, and the rows that show how far they are.

`core.updates` does the work and holds the state; everything here only starts it and draws it. The rows are in the
Updates panel and in the add-on's Preferences (`draw`), and a new version is also named at the top of Import
(`draw_notice`) until its cross is clicked.
"""

import bpy

from ..core import package, updates
from . import stepped

# Blender's own jobs an update waits for.
JOBS = (("RENDER", "the render"), ("OBJECT_BAKE", "the bake"))


def running(context):
    """What has to end before the add-on may be replaced, as text, or ""."""
    from . import ops_library
    if stepped.busy():
        return "the running import"
    if ops_library.status["building"]:
        return "the model library"
    for name, text in JOBS:
        if bpy.app.is_job_running(name):
            return text
    for window in context.window_manager.windows:
        for operator in window.modal_operators:
            if operator.bl_idname.startswith("WW_OT_"):
                return operator.bl_label
    return ""


class WW_OT_addon_check(bpy.types.Operator):
    """Look for a new version of the add-on on GitHub. Nothing is installed"""
    bl_idname = "ww.addon_check"
    bl_label = "Check for Updates"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        if not bpy.app.online_access:
            cls.poll_message_set("Blender's online access is off")
            return False
        return not updates.working()

    def execute(self, context):
        return {"FINISHED"} if updates.begin_check() else {"CANCELLED"}


class WW_OT_addon_update(bpy.types.Operator):
    """Download the new version and install it. Your settings, the model library and the open file stay"""
    bl_idname = "ww.addon_update"
    bl_label = "Update"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        if updates.state["found"] is None or updates.working() or updates.place_problem():
            return False
        if not bpy.app.online_access:
            cls.poll_message_set("Blender's online access is off")
            return False
        waits = running(context)
        if waits:
            cls.poll_message_set("Wait until %s is finished" % waits)
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=340, title="Update " + package.PRODUCT,
                                                          confirm_text="Update")

    def draw(self, context):
        found = updates.state["found"]
        column = self.layout.column()
        if found is None:
            return
        column.label(text="From %s to %s (%d MB)" % (updates.state["version"], found["version"],
                                                     max(1, round(found["size"] / 1e6))))
        if bpy.data.is_dirty:
            column.label(text="Save your file first: it has unsaved changes", icon="ERROR")
        column.label(text="Restart Blender afterwards")

    def execute(self, context):
        return {"FINISHED"} if updates.begin_update() else {"CANCELLED"}


class WW_OT_addon_update_cancel(bpy.types.Operator):
    """Stop the download. The installed version stays as it is"""
    bl_idname = "ww.addon_update_cancel"
    bl_label = "Cancel"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        updates.cancel()
        return {"FINISHED"}


class WW_OT_addon_update_hide(bpy.types.Operator):
    """Hide this message until the next new version. The Updates panel still shows this one"""
    bl_idname = "ww.addon_update_hide"
    bl_label = "Hide Message"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        updates.hide()
        return {"FINISHED"}


# ---------------------------------------------------------------------- the rows

def lines(layout, texts, icon):
    column = layout.column(align=True)
    for number, text in enumerate(texts):
        column.label(text=text, icon=icon if number == 0 else "BLANK1")


def draw_offline(layout):
    """Why Blender may not go online, and the way to allow it. Returns False when it may."""
    if bpy.app.online_access:
        return False
    if bpy.app.online_access_override:
        lines(layout, ("Blender is in offline mode",), "INFO")
    else:
        lines(layout, ("Blender's online access is off",), "INFO")
        layout.operator("extensions.userpref_allow_online_popup", text="Allow Online Access…")
    return True


def draw_check(layout, text="Check for Updates"):
    if not draw_offline(layout):
        layout.operator("ww.addon_check", text=text, icon="FILE_REFRESH")


def draw_buttons(layout, found, text="Update"):
    """Update (when this copy can be updated here) and What's New."""
    problem = updates.place_problem()
    if problem:
        lines(layout, problem, "INFO")
    here = not problem and not updates.other_blender(found)
    if here:
        here = not draw_offline(layout)
    row = layout.row(align=True)
    if here:
        row.operator("ww.addon_update", text=text, icon="IMPORT")
    row.operator("wm.url_open", text="What's New", icon="URL").url = updates.release_page(found)


def draw_progress(layout, context):
    """The rows while something runs. Returns False when nothing does."""
    state = updates.state
    if state["phase"] == "checking":
        layout.label(text="Checking…", icon="TIME")
    elif state["phase"] == "downloading":
        row = layout.row(align=True)
        row.progress(factor=state["progress"], type="BAR", text="Downloading %s" % state["found"]["version"])
        row.operator("ww.addon_update_cancel", text="", icon="X")
    elif state["phase"] == "installing":
        waits = running(context)
        layout.label(text="Waiting for %s…" % waits if waits else "Installing…", icon="TIME")
    else:
        return False
    return True


def draw_result(layout):
    """The rows of an update that has ended. Returns False when there was none."""
    state = updates.state
    if state["phase"] == "updated":
        lines(layout, ("Updated to %s" % state["version"], "Restart Blender"), "CHECKMARK")
    elif state["phase"] == "failed" and state["retry"] == "update" and state["found"] is not None:
        lines(layout, state["lines"], "ERROR")
        draw_buttons(layout, state["found"], text="Try Again")
    else:
        return False
    return True


def draw(layout, context):
    """The whole state: in the Updates panel and in the Preferences."""
    state = updates.state
    found = state["found"]
    layout.label(text="%s %s" % (package.PRODUCT, state["version"]))
    if draw_progress(layout, context) or draw_result(layout):
        return
    if state["phase"] == "available":
        row = layout.row()
        row.label(text="Version %s is available" % found["version"], icon="INFO")
        if bpy.app.online_access:
            row.operator("ww.addon_check", text="", icon="FILE_REFRESH", emboss=False)
        draw_buttons(layout, found)
    elif state["phase"] == "blender":
        lines(layout, ("Version %s is available" % found["version"], "It needs " + updates.other_blender(found)),
              "INFO")
        draw_buttons(layout, found)
    elif state["phase"] == "failed":
        lines(layout, state["lines"], "ERROR")
        draw_check(layout, text="Try Again")
    else:
        if state["phase"] == "current":
            layout.label(text="Up to date", icon="CHECKMARK")
        draw_check(layout)


def draw_notice(layout, context):
    """At the top of Import: a new version, its download and its end. Nothing at any other time."""
    state = updates.state
    found = state["found"]
    if state["phase"] == "updated":
        draw_result(layout.box())
        return
    if found is None or found["version"] == state["hidden"] or updates.other_blender(found):
        return
    if state["phase"] == "checking":
        return
    box = layout.box()
    if draw_progress(box, context) or draw_result(box):
        return
    row = box.row()
    row.label(text="Version %s is available" % found["version"], icon="INFO")
    row.operator("ww.addon_update_hide", text="", icon="X", emboss=False)
    draw_buttons(box, found)


CLASSES = (WW_OT_addon_check, WW_OT_addon_update, WW_OT_addon_update_cancel, WW_OT_addon_update_hide)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
