"""One rule for every long button: a progress line in the status bar while it runs, and afterwards a status row
under the button, as Run Setup has: one line saying what happened, with a button that opens the full text.

The rows are kept per character, on its armature (`ww_status`: {button: [line, icon, text name]}), so the panel shows
the selected character's own results. The full text is a Text datablock, `WW_<Button>_<Character>`.
"""

import contextlib

import bpy

STATUS = "ww_status"
LINE_WIDTH = 60                     # the row's text, clipped: the full line is in the text


def character_name(armature):
    from ..core import multi, naming
    return multi.character_of(armature) or naming.strip_suffix(armature.name)


@contextlib.contextmanager
def busy(context, name, verb, label="working"):
    """The status bar's progress line around a button that runs at once (no dialog in between). Yields the
    progress, or None without a window."""
    progress = None
    if getattr(context, "window", None) is not None and not bpy.app.background:
        from . import ops_setup
        progress = ops_setup.Progress(context, name, verb)
        progress.step(label, 0.1)
    try:
        yield progress
    finally:
        if progress is not None:
            progress.end()
            context.workspace.status_text_set(None)


def text_name(key, armature):
    return "WW_%s_%s" % (key, character_name(armature))


def record(armature, key, line, details=(), problem=False, text=None):
    """Keep the button's result for its status row: `line`, then `details` written to its text (or `text`, the name
    of a text the button wrote itself). The icon: an error, a warning when there are details, else a tick."""
    if armature is None:
        return
    name = text
    if name is None:
        name = text_name(key, armature)
        found = bpy.data.texts.get(name) or bpy.data.texts.new(name)
        found.clear()
        found.write("\n".join([line] + [str(d) for d in details]) + "\n")
    icon = "ERROR" if problem else ("INFO" if details else "CHECKMARK")
    rows = dict(armature.get(STATUS) or {})
    rows[key] = [line, icon, name]
    armature[STATUS] = rows


def draw(layout, armature, key):
    """The button's status row, when it has run for this character."""
    rows = armature.get(STATUS) if armature is not None else None
    entry = rows.get(key) if rows else None
    if entry is None:
        return
    line, icon, name = entry[0], entry[1], entry[2]
    row = layout.row(align=True)
    row.label(text=line if len(line) <= LINE_WIDTH else line[:LINE_WIDTH - 1] + "…", icon=icon)
    if name and name in bpy.data.texts:
        row.operator("ww.open_report", text="", icon="TEXT").name = name
