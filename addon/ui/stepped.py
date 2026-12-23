"""Long buttons that run in steps, the way Blender's own bakes do: the work hands control back to Blender between
its steps, so the window stays drawn and answers, the status bar shows a progress bar with a Cancel button, and Esc
stops the run.

A long job is a generator. It yields a progress label between pieces of work, either a string or (label, fraction),
fraction being how far through the job is (0 to 1, or None when not known). Its `return` value is the operator
result ({"FINISHED"} or {"CANCELLED"}). A job that calls another job uses `yield from`.

- `core.steps.run_through(job, progress)` runs a job at once from start to end, telling `progress` (an `ops_setup.Progress`,
  or None) each label. Scripts, background runs and `EXEC_DEFAULT` calls use it: they get the result when the call
  returns, as before.
- `Stepped` is the operator mixin. `start(context, job, title)` runs the job in steps from a modal operator: each
  timer tick advances it for about `TICK_SECONDS`, then gives Blender back.

While a job runs, only view navigation, Esc and clicks on the status bar reach Blender; every other key and click is
held back, so nothing can change the scene under the job. Cancel (or Esc) stops the job between two steps and
removes everything it made: each data-block that was not in the file when it started, and the window's scene goes
back to the one it showed. A cancelled run leaves no undo step, so Ctrl+Z still goes to what came before it. A
finished run is one undo step.
"""

import time

import bpy

from ..core import steps

TICK_SECONDS = 0.2                  # work done per timer tick before Blender gets control back
TIMER_SECONDS = 0.01
STATUS_STRIP = 1.6                  # the status bar's height in UI units, for letting its clicks through

# Events that only move the view: they reach Blender while a job runs.
NAVIGATION = frozenset((
    "MOUSEMOVE", "INBETWEEN_MOUSEMOVE", "MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "WHEELINMOUSE",
    "WHEELOUTMOUSE", "TRACKPADPAN", "TRACKPADZOOM", "MOUSEROTATE", "MOUSESMARTZOOM", "WINDOW_DEACTIVATE",
    "NDOF_MOTION", "NDOF_BUTTON_MENU", "NDOF_BUTTON_FIT", "NDOF_BUTTON_TOP", "NDOF_BUTTON_BOTTOM", "NDOF_BUTTON_LEFT",
    "NDOF_BUTTON_RIGHT", "NDOF_BUTTON_FRONT", "NDOF_BUTTON_BACK", "NDOF_BUTTON_ISO1", "NDOF_BUTTON_ISO2",
    "NDOF_BUTTON_ROLL_CW", "NDOF_BUTTON_ROLL_CCW", "NDOF_BUTTON_SPIN_CW", "NDOF_BUTTON_SPIN_CCW",
    "NDOF_BUTTON_TILT_CW", "NDOF_BUTTON_TILT_CCW", "NDOF_BUTTON_ROTATE", "NDOF_BUTTON_PANZOOM",
    "NDOF_BUTTON_DOMINANT", "NDOF_BUTTON_PLUS", "NDOF_BUTTON_MINUS",
))
# Number-pad view keys, let through without Ctrl or Alt (with them, some keys move the camera to the view).
NUMPAD = frozenset(("NUMPAD_%d" % n for n in range(10))) | frozenset((
    "NUMPAD_PERIOD", "NUMPAD_SLASH", "NUMPAD_PLUS", "NUMPAD_MINUS"))

BUSY_MESSAGE = "Another long button is still running: wait for it, or press Esc to stop it"


class Job:
    """The running job: its generator, the progress shown, and what the file held when it started."""

    def __init__(self, generator, title):
        self.generator = generator
        self.title = title
        self.label = "starting"
        self.fraction = 0.0
        self.started = time.perf_counter()
        self.cancel_asked = False
        self.snapshot = Snapshot()
        self.undos = []                     # what the job changed on data that was there before it (`steps.on_cancel`)
        self.afters = []                    # state worked out again once the job's part is gone (`steps.after_cancel`)
        self.notes = []                     # what a cancel cannot bring back, for its message (`steps.cancel_note`)

    def advance(self, seconds):
        """Run the job for about `seconds`. Returns None while it goes on, else its result."""
        end = time.perf_counter() + seconds
        while True:
            try:
                with steps.collecting(self.undos, self.afters, self.notes):
                    shown = next(self.generator)
            except StopIteration as stop:
                return stop.value or {"FINISHED"}
            self.show(shown)
            if self.cancel_asked or time.perf_counter() >= end:
                return None

    def show(self, shown):
        label, fraction = steps.split(shown)
        if label:
            self.label = label
        if fraction is not None:
            self.fraction = max(0.0, min(1.0, float(fraction)))

    def elapsed(self):
        seconds = int(time.perf_counter() - self.started)
        return "%d:%02d" % (seconds // 60, seconds % 60)

    def close(self):
        """Stop the generator: its `finally` blocks run now, while the data they touch still exists."""
        try:
            self.generator.close()
        except Exception as error:          # a cleanup that fails must not keep the run going
            print("Stopping the run: %s" % error)


ACTIVE = None                       # the running Job, or None


def busy():
    return ACTIVE is not None


# -- what Cancel removes -------------------------------------------------------------------------------------------

def id_collections():
    """The names of `bpy.data`'s collections of data-blocks."""
    found = []
    for prop in bpy.data.bl_rna.properties:
        if prop.type != "COLLECTION" or prop.identifier in ("window_managers", "workspaces", "screens"):
            continue
        fixed = getattr(prop, "fixed_type", None)
        if fixed is not None and fixed.base is not None and isinstance(getattr(bpy.data, prop.identifier, None),
                                                                        bpy.types.bpy_prop_collection):
            found.append(prop.identifier)
    return found


class Snapshot:
    """What the file holds when a job starts: each data-block (by its session id), and each window's scene and view
    layer."""

    def __init__(self):
        self.ids = {name: {block.session_uid for block in getattr(bpy.data, name)} for name in id_collections()}
        self.scenes = []
        wm = bpy.context.window_manager
        for window in (wm.windows if wm is not None else ()):
            self.scenes.append((window, window.scene, window.view_layer))

    def new_blocks(self):
        """The data-blocks made since the snapshot."""
        found = []
        for name, known in self.ids.items():
            found.extend(block for block in getattr(bpy.data, name) if block.session_uid not in known)
        return found

    def restore(self):
        """Put each window's scene back and remove what was made since the snapshot. Returns how many data-blocks
        were removed."""
        for window, scene, layer in self.scenes:
            try:
                if window.scene != scene:
                    window.scene = scene
                if window.view_layer != layer:
                    window.view_layer = layer
            except (ReferenceError, AttributeError, TypeError):
                pass
        made = self.new_blocks()
        if made:
            bpy.data.batch_remove(made)
        return len(made)


def cancel(job):
    """Stop `job`, put back what it changed and remove what it made, then work out again what follows from the scene.
    Returns how many data-blocks were removed."""
    job.close()
    for undo in reversed(job.undos):
        try:
            undo()
        except Exception as error:          # one that fails must not keep the rest from running
            print("Putting back what the run changed: %s" % error)
    removed = job.snapshot.restore()
    for redo in job.afters:
        try:
            redo()
        except Exception as error:
            print("Working the scene out again: %s" % error)
    return removed


# -- the operator mixin --------------------------------------------------------------------------------------------

class Stepped:
    """Mixin for an operator whose long work is a job. `start` runs it in steps; it returns RUNNING_MODAL."""

    def start(self, context, job, title):
        global ACTIVE
        if ACTIVE is not None:
            job.close()
            self.report({"WARNING"}, BUSY_MESSAGE)
            return {"CANCELLED"}
        ACTIVE = Job(job, title)
        self._job = ACTIVE
        self._window = context.window
        wm = context.window_manager
        self._step_timer = wm.event_timer_add(TIMER_SECONDS, window=context.window)
        if not getattr(self, "_modal", False):  # a second handler would outlive the operator and crash Blender
            wm.modal_handler_add(self)
            self._modal = True
        redraw_status(context)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        job = getattr(self, "_job", None)
        if job is None:                         # not stepping (`AfterDialog` waiting for its dialog to go)
            return self.modal_waiting(context, event)
        if job is not ACTIVE:                   # stopped from outside (a file loading, an undo)
            return self.finish(context, {"CANCELLED"})
        if event.type == "TIMER":
            if job.cancel_asked:
                return self.stop(context)
            try:
                result = job.advance(TICK_SECONDS)
            except Exception:
                removed = cancel(job)           # what the run made so far is removed, as a cancel would
                self.finish(context, None)
                from . import errors            # one readable line, as for any button's error
                return errors.failed(self, getattr(self, "bl_label", "") or type(self).__name__,
                                     note="What it had made was removed (%d data-block%s), so the file is as "
                                          "before it ran" % (removed, "" if removed == 1 else "s"))
            if result is not None:
                return self.finish(context, result or {"FINISHED"})
            redraw_status(context)
            return {"PASS_THROUGH"}             # other timers belong to other handlers
        if event.type == "ESC" and event.value == "PRESS":
            job.cancel_asked = True
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"} if lets_through(context, event) else {"RUNNING_MODAL"}

    def modal_waiting(self, context, event):
        return {"PASS_THROUGH"}

    def stop(self, context):
        job = self._job
        label, notes = job.label, list(job.notes)
        removed = cancel(job)
        message = "Stopped at %s: nothing kept (%d data-block%s removed)" % (label, removed,
                                                                         "" if removed == 1 else "s")
        if notes:
            self.report({"WARNING"}, "%s. %s" % (message, " ".join(notes)))
        else:
            self.report({"INFO"}, message)
        return self.finish(context, {"CANCELLED"})

    def finish(self, context, result):
        global ACTIVE
        if ACTIVE is self._job:
            ACTIVE = None
        self._job = None
        timer = getattr(self, "_step_timer", None)
        if timer is not None:
            try:
                context.window_manager.event_timer_remove(timer)
            except (ReferenceError, ValueError, RuntimeError):
                pass
            self._step_timer = None
        try:
            context.workspace.status_text_set(None)
        except (AttributeError, ReferenceError):
            pass
        redraw_status(context)
        return result

    def cancel(self, context):
        """Blender ends the operator (quitting, or the window closing): stop the job and remove what it made."""
        job = getattr(self, "_job", None)
        if job is not None and job is ACTIVE:
            cancel(job)
            self.finish(context, None)


def lets_through(context, event):
    """Whether `event` may reach Blender while a job runs: view navigation, and clicks on the status bar."""
    kind = event.type
    if kind in NAVIGATION:
        return True
    if kind in NUMPAD:
        return not (event.ctrl or event.alt)
    if kind in ("LEFTMOUSE", "RIGHTMOUSE"):
        return on_status_bar(context, event)
    return False


def on_status_bar(context, event):
    """Whether the mouse is over the status bar, the strip along the window's bottom edge."""
    scale = context.preferences.system.ui_scale if context.preferences is not None else 1.0
    return event.mouse_y <= STATUS_STRIP * 20.0 * scale


def redraw_status(context):
    """Tag the status bar and the panels for drawing (they show the progress)."""
    screen = getattr(getattr(context, "window", None), "screen", None)
    if screen is None:
        return
    for area in screen.areas:
        if area.type in ("VIEW_3D", "PROPERTIES"):
            area.tag_redraw()
    try:
        context.workspace.status_text_set(None)
    except (AttributeError, ReferenceError):
        pass


# -- the status bar and the panel ------------------------------------------------------------------------------------

def draw_status_bar(self, context):
    job = ACTIVE
    if job is None:
        return
    layout = self.layout
    row = layout.row(align=True)
    row.progress(factor=job.fraction, type="BAR", text="%s: %s  %s" % (job.title, job.label, job.elapsed()))
    row.operator(WW_OT_stepped_cancel.bl_idname, text="", icon="X")


def draw_busy(layout):
    """The running job's progress in a panel, in place of its buttons. Returns True while a job runs."""
    job = ACTIVE
    if job is None:
        return False
    column = layout.column(align=True)
    column.progress(factor=job.fraction, type="BAR", text="%s: %s" % (job.title, job.label))
    column.label(text="Esc or the status bar's cross stops it", icon="INFO")
    return True


class WW_OT_stepped_cancel(bpy.types.Operator):
    """Stop the running import and remove what it made"""

    bl_idname = "ww.stepped_cancel"
    bl_label = "Stop"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        return ACTIVE is not None

    def execute(self, context):
        if ACTIVE is not None:
            ACTIVE.cancel_asked = True
        return {"FINISHED"}


# -- a file loading or an undo while a job runs ------------------------------------------------------------------------

@bpy.app.handlers.persistent
def _stop_for_load(*_args):
    """A file is about to load: the job's scene is going away, so it stops without removing anything."""
    global ACTIVE
    job, ACTIVE = ACTIVE, None
    if job is not None:
        job.close()


@bpy.app.handlers.persistent
def _stop_for_undo(*_args):
    """An undo is about to run: it brings back the file as it was before the job, so the job stops and keeps nothing
    of its own."""
    global ACTIVE
    job, ACTIVE = ACTIVE, None
    if job is not None:
        job.close()


HANDLERS = (("load_pre", _stop_for_load), ("undo_pre", _stop_for_undo), ("redo_pre", _stop_for_undo))


# -- the window kept drawn ---------------------------------------------------------------------------------------------

def keep_window_drawn():
    """Ask Windows not to swap Blender's window for a frozen copy when one step takes a few seconds. Applies to the
    whole Blender session, and can't be undone until Blender restarts. Returns True when it was asked."""
    import sys
    if sys.platform != "win32" or bpy.app.background:
        return False
    try:
        import ctypes
        ctypes.windll.user32.DisableProcessWindowsGhosting()
    except (OSError, AttributeError):
        return False
    return True


def apply_window_preference(context=None):
    from ..core import prefs
    found = prefs.get(context)
    if found is not None and getattr(found, "keep_window_drawn", False):
        keep_window_drawn()


CLASSES = (WW_OT_stepped_cancel,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    try:                                # never two copies of the status bar's progress
        bpy.types.STATUSBAR_HT_header.remove(draw_status_bar)
    except ValueError:
        pass
    bpy.types.STATUSBAR_HT_header.append(draw_status_bar)
    for name, handler in HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        if handler not in handlers:
            handlers.append(handler)
    apply_window_preference()


def unregister():
    global ACTIVE
    if ACTIVE is not None:
        ACTIVE.close()
        ACTIVE = None
    for name, handler in HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        if handler in handlers:
            handlers.remove(handler)
    try:
        bpy.types.STATUSBAR_HT_header.remove(draw_status_bar)
    except ValueError:
        pass
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
